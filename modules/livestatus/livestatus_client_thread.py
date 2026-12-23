# -*- coding: utf-8 -*-



import time
import re
import socket
import threading
import errno
import select
import copy
import traceback

from shinken.log import logger

from .livestatus_obj import LiveStatus
from .livestatus_response import LiveStatusListResponse, encode_part
from .livestatus_query_error import LiveStatusQueryError
from .livestatus_response import LiveStatusResponse

#############################################################################

RECV_SIZE = 8192

# A request ends with an empty line. Each line ends with a line feed, which
# may follow a carriage return.
END_OF_REQUEST = re.compile(rb'\r?\n\r?\n')

# Default size limit of one request, in bytes
MAX_REQUEST_SIZE = 1024 * 1024

# Seconds without any data after which a connection is closed: in the middle of
# a request or of an answer, and (default value) between two requests.
IO_TIMEOUT = 90
IDLE_TIMEOUT = 300

#############################################################################

class LiveStatusClientError(Exception):
    pass

class Error:

    class ClientError(LiveStatusClientError):
        pass
    class ClientReadError(LiveStatusClientError):
        pass
    class ClientWriteError(LiveStatusClientError):
        pass
    class ClientTimeout(LiveStatusClientError):
        pass
    class ClientLeft(LiveStatusClientError):
        ''' When we try to read a request from the client but it has closed its connection '''

    class Interrupted(LiveStatusClientError):
        pass

    client_error = ClientError('Error on communication channel')
    client_left = ClientLeft('Client closed connection')
    interrupted = Interrupted('interrupted')

#############################################################################

class LiveStatusClientThread(threading.Thread):
    ''' A LiveStatus Client Thread will handle a full LS client connection.
    '''
    def __init__(self, client_sock, client_address, livestatus_broker):
        '''
        :param client_sock: The socket instance of the client.
        :param client_address:  The address of the client.
        :param livestatus_broker:
        :type livestatus_broker: .livestatus_broker.LiveStatus_broker
        '''
        super(LiveStatusClientThread, self).__init__()
        client_sock.setblocking(False)  # else a slow reader blocks send() for ever
        self.client_sock = client_sock
        self.client_address = client_address
        # For the logs: an accepted unix socket has an empty address
        self.client_name = ('%s:%s' % client_address[:2] if isinstance(client_address, tuple)
                            else 'unix socket')
        broker = self.livestatus_broker = livestatus_broker
        broker_db = copy.copy(broker.db)
        broker_db.max_logs_age = 0
        self.livestatus = LiveStatus(broker.datamgr, broker.query_cache,
                                     broker_db, broker.pnp_path, broker.from_q,
                                     counters=broker.livestatus.counters)
        self.stop_requested = False
        self.buffer = bytearray()  # data received and not handled yet
        self.searched = 0  # no end of request before this position of the buffer
        self.max_request_size = broker.max_request_size
        self.start_time = time.time()
        # Monotonic times, only used for the timeouts
        self.last_read = self.last_write = time.monotonic()
        self.write_timeout = self.read_timeout = IO_TIMEOUT
        self.idle_timeout = broker.idle_timeout
        self.logger = logger
        self.last_query_time = None
        self.requests_received = 0  # number of requests received

    def __str__(self):
        return 'livestatus-th-%s nr=%s' % (self.ident, self.requests_received)

    def get_request(self):
        ''' Try to get the next request available in our input buffer.
        If there is one:
            -> returns it (with its ending empty line) and clear the input buffer of it.
        If none is yet fully available:
            -> returns None.
        '''
        while True:
            end = END_OF_REQUEST.search(self.buffer, self.searched)
            if end is None:
                # The end of request may be cut between two reads: its first
                # 3 bytes at most (CR LF CR) are already there.
                self.searched = max(0, len(self.buffer) - 3)
                return None
            request = self._pop_request(end.end())
            if request.strip():  # else only empty lines before the request
                return request

    def _pop_request(self, size):
        ''' Remove the first `size´ bytes from the input buffer and return them. '''
        request = bytes(self.buffer[:size])
        del self.buffer[:size]
        self.searched = 0
        self.requests_received += 1
        return request

    def _get_last_request(self):
        ''' The client has closed its sending side: like MK Livestatus, take the
        end of the input as the end of the request.
        '''
        last_line = self.buffer.rfind(b'\n') + 1
        if self.buffer.startswith(b'COMMAND', last_line):
            # The client may have died in the middle of the line: never run
            # a command which may be cut (on another host, for example).
            self.logger.warning("[Livestatus] Command from %s dropped: the connection was closed "
                                "before the end of its line", self.client_name)
            del self.buffer[last_line:]
        if not self.buffer.strip():
            raise Error.client_left
        return self._pop_request(len(self.buffer))

    def _wait_socket(self, event):
        ''' Wait for at most one second until the client socket is ready, in error
        or closed. No select() here: it refuses the file descriptors above 1023.
        :param event: select.POLLIN or select.POLLOUT
        :return: False if nothing happened
        '''
        poller = select.poll()
        poller.register(self.client_sock, event)
        return bool(poller.poll(1000))

    def _read(self, size=RECV_SIZE):
        '''Read at most `size´ bytes of data.
        :return: the data read.
        '''
        try:
            data = self.client_sock.recv(size)
        except BlockingIOError:
            return b''
        except OSError as err:
            raise Error.ClientReadError('Could not read from client: %s' % err)
        if not data:
            raise Error.client_left
        self.last_read = time.monotonic()
        return data

    def read_request(self):
        '''
        :return: a full bytes buffer which should contain a valid LiveStatus request
        '''
        request = self.get_request()  # there can be already buffered request
        if request is not None:
            return request

        self.last_read = time.monotonic()  # the time spent on the last answer does not count
        while not self.stop_requested:
            if self._wait_socket(select.POLLIN):
                try:
                    self.buffer += self._read()
                except Error.ClientLeft:
                    return self._get_last_request()

                request = self.get_request()
                if request is not None:
                    self.last_query_time = time.time()
                    return request
                if len(self.buffer) > self.max_request_size:
                    raise Error.ClientError('Request larger than %d bytes refused'
                                            % self.max_request_size)
                continue
            silence = time.monotonic() - self.last_read
            if self.buffer.strip():
                if silence > self.read_timeout:
                    raise Error.ClientTimeout('Timeout reading full request from client')
            elif silence > self.idle_timeout:
                self.logger.debug('Client %s closed: idle for %d seconds',
                                  self.client_name, silence)
                raise Error.client_left

        raise Error.Interrupted('We have been interrupted')

    def _send_data(self, data):
        if not data:
            return
        # Responses are built with str: encode them only here, like the
        # response does to compute its length.
        data = memoryview(encode_part(data))
        self.last_write = time.monotonic()

        while not self.stop_requested:
            try:
                sent = self.client_sock.send(data)
            except BlockingIOError:
                if (not self._wait_socket(select.POLLOUT)
                        and time.monotonic() - self.last_write > self.write_timeout):
                    raise Error.ClientTimeout('write timeout')
                continue
            except OSError as err:
                raise Error.ClientWriteError('Could not send response: %s' % err)
            self.last_write = time.monotonic()
            data = data[sent:]
            if not data:
                return

        raise Error.interrupted

    def send_response(self, response):
        if not isinstance(response, LiveStatusListResponse):
            response = [response]
        for data in response:
            self._send_data(data)

    def request_stop(self):
        self.stop_requested = True

    def handle_wait_query(self, wait, query):
        while not self.stop_requested:
            if wait.condition_fulfilled():
                break
            elif wait.wait_timeout:
                now = time.time()
                if now - wait.wait_start > wait.wait_timeout:
                    break
            time.sleep(1)
        else:
            raise Error.Interrupted
        output, _ = query.process_query()
        return output


    def handle_request(self, request_data):
        response, _ = self.livestatus.handle_request(request_data)

        try:
            if not response:
                # COMMAND requests (and unparsable input) produce no
                # output at all: there is nothing to send back.
                return
            if type(response) is list:
                # A wait query is returned as [wait_query, query].
                response = self.handle_wait_query(*response)
            if response:
                self.send_response(response)
        except LiveStatusQueryError as err:
            code, detail = err.args
            response = LiveStatusResponse()
            response.set_error(code, detail)
            if 'fixed16' in request_data:
                response.responseheader = 'fixed16'
            output, _ = response.respond()
            self.send_response(output)

    def run(self):
        assert isinstance(self.livestatus, LiveStatus)
        self.livestatus.db.open()
        try:
            while not self.stop_requested:
                # note: self.stop_requested is(SHOULD BE) checked in all our inner loops
                request_bytes = self.read_request()
                # The rest of the livestatus query pipeline was written for
                # Python 2, where str was bytes: decode once here so string
                # ops like "':' in line" downstream keep working on Python 3.
                self.handle_request(request_bytes.decode('utf-8', 'replace'))
        except Error.Interrupted:
            pass
        except Error.ClientLeft as err:
            if self.buffer.strip():
                self.logger.error('Client %s left while some data remaining in input buffer: %s',
                                  self.client_name, err)
        except LiveStatusClientError as err:
            self.logger.error('LiveStatusClientError from %s: %s', self.client_name, err)
        except Exception as err:
            self.logger.error('Unexpected error: %s ; traceback: %s', err, traceback.format_exc())
        finally:
            try:
                self.client_sock.shutdown(socket.SHUT_RDWR)
            except OSError as err:
                if err.errno != errno.ENOTCONN:  # else already closed by the client
                    self.logger.warning('Error on client socket shutdown: %s', err)
            try:
                self.client_sock.close()
            except Exception as err:
                self.logger.warning('Error on client socket close: %s', err)
            try:
                self.livestatus.db.close()
            except Exception as err:
                self.logger.warning('Error on close database: %s', err)
