#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#     Gabes Jean, naparuba@gmail.com
#     Gerhard Lausser, Gerhard.Lausser@consol.de
#     Gregory Starck, g.starck@gmail.com
#     Hartmut Goebel, h.goebel@goebel-consult.de
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

import base64
import errno
import gc
import os
import socket
from io import BytesIO

import pickle
import zlib
import json

# Pycurl part
import pycurl

pycurl.global_init(pycurl.GLOBAL_ALL)

try:
    from urllib import urlencode
except ImportError:
    from urllib.parse import urlencode

from shinken.bin import VERSION
from shinken.log import logger
from shinken.misc.common import RateLimiter
from shinken.misc.sharedsecret import HEADER as SECRET_HEADER

PYCURL_VERSION = pycurl.version_info()[1]


class HTTPException(Exception):
    pass


class HTTPNobodyThere(HTTPException):
    """The connection is refused, or the host has no address like a container that is
    stopped: the daemon is not only slow to answer, it does not run."""


class HTTPNotReady(HTTPException):
    """The daemon answers that it can not do it for now (error 503): it stops, or it has no
    configuration. It did nothing with what we sent."""


class HTTPSecretRefused(HTTPException):
    """The daemon answers, but it has not the same shared secret: it will not do anything
    for us before one of us is restarted with the right one."""


class HTTPAbandoned(HTTPException):
    """We stop, so we did not wait for the answer: see abandon_requests_if."""


# Keep this alias for callers while exposing an exception class.  A tuple here
# cannot be nested in clauses such as ``except (HTTPExceptions, KeyError)`` on
# Python 3.
HTTPExceptions = HTTPException


# Given to every client that does not choose its own value: the daemon sets them
# once, before its first connection
_client_defaults = {'shared_secret': '', 'ca_cert': ''}

# Called about each second during a request, and more often when data is
# exchanged. If it returns True, the request is abandoned: see abandon_requests_if
_is_stopping = None

# curl looks for the address of a daemon in a thread, and waits for the end of this thread
# when the connection is freed. In a forked process (worker, external module) the thread
# does not exist: the wait has no end, or the process crashes. So what the daemon left to
# the garbage collector is never freed there
os.register_at_fork(after_in_child=gc.freeze)

_refusals = RateLimiter()
_unverified = RateLimiter(period=24 * 3600)


def set_client_defaults(shared_secret='', ca_cert=''):
    """Set what the clients of this process use to talk to the other daemons."""
    _client_defaults.update(shared_secret=shared_secret, ca_cert=ca_cert)


def abandon_requests_if(is_stopping):
    """Do not wait for the end of the requests of this process when it has to stop.

    A signal is only handled between two instructions of Python: without this, the
    process would see it at the end of the request, 120 seconds later at worst.

    :param is_stopping: a function that returns True when the process has to stop
    """
    global _is_stopping
    _is_stopping = is_stopping


def _progress(*_sizes):
    return 1 if _is_stopping is not None and _is_stopping() else 0


class FileReader:
    def __init__(self, fp):
        self.fp = fp
    
    
    def read_callback(self, size):
        return self.fp.read(size)


def _share_local_port(fd, purpose):
    """The system can give the port 50000 to one of our connections, that we keep for days: without
    this option Livestatus, for example, cannot listen on its port any more."""
    sock = socket.socket(fileno=fd)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    finally:
        # It belongs to curl. With a copy, a daemon that has no descriptor left would stop here
        sock.detach()
    return pycurl.SOCKOPT_OK


class HTTPClient(object):
    def __init__(self, address='', port=0, use_ssl=False, timeout=3,
                 data_timeout=120, uri='', strong_ssl=False, proxy='', shared_secret=None,
                 ca_cert=None):
        """
        :param bool strong_ssl: check that the certificate of the server is
            valid and carries the name used to reach it
        :param str shared_secret: sent with each request; None for the one of
            this daemon, '' to send none (external host)
        :param str ca_cert: file of the authority that must have signed the
            certificate of the server; None for the one of this daemon, '' for
            the authorities of the system
        """
        self.to_daemon = shared_secret != ''
        if shared_secret is None:
            shared_secret = _client_defaults['shared_secret']
        if ca_cert is None:
            ca_cert = _client_defaults['ca_cert']
        self.address = address
        self.port = port
        self.timeout = timeout
        self.data_timeout = data_timeout
        
        if not uri:
            if use_ssl:
                self.uri = "https://%s:%s/" % (self.address, self.port)
            else:
                self.uri = "http://%s:%s/" % (self.address, self.port)
        else:
            self.uri = uri
        
        if self.uri.startswith('https:') and not (strong_ssl or ca_cert) \
                and _unverified.allows('warning'):
            logger.warning("The certificate of %s is not verified, nor those of the other "
                           "daemons: anybody can pretend to be one of them. Set ca_cert to the "
                           "certificate of your authority", self.uri)

        self.get_con = self.__create_con(proxy, strong_ssl, shared_secret, ca_cert)
        self.post_con = self.__create_con(proxy, strong_ssl, shared_secret, ca_cert)
        self.put_con = self.__create_con(proxy, strong_ssl, shared_secret, ca_cert)
    
    
    def __create_con(self, proxy, strong_ssl, shared_secret, ca_cert):
        con = pycurl.Curl()
        con.setopt(con.VERBOSE, 0)
        # Remove the Expect: 100-Continue default behavior of pycurl, because swsgiref do not
        # manage it
        headers = ['Expect:', 'Keep-Alive: 300', 'Connection: Keep-Alive']
        if shared_secret:
            headers.append('%s: %s' % (SECRET_HEADER, shared_secret))
        con.setopt(pycurl.HTTPHEADER, headers)
        con.setopt(pycurl.USERAGENT, 'shinken:%s pycurl:%s' % (VERSION, PYCURL_VERSION))
        # A daemon never redirects: following would send our data elsewhere
        con.setopt(pycurl.FOLLOWLOCATION, 0)
        con.setopt(pycurl.FAILONERROR, True)
        con.setopt(pycurl.CONNECTTIMEOUT, self.timeout)
        con.setopt(pycurl.SOCKOPTFUNCTION, _share_local_port)
        con.setopt(pycurl.HTTP_VERSION, pycurl.CURL_HTTP_VERSION_1_1)
        con.setopt(pycurl.NOPROGRESS, 0)
        con.setopt(pycurl.XFERINFOFUNCTION, _progress)
        
        # An empty string makes curl ignore http_proxy, https_proxy and all_proxy:
        # the environment of a daemon must not divert the exchanges between daemons
        con.setopt(pycurl.PROXY, proxy)
        
        con.setopt(pycurl.SSLVERSION, pycurl.SSLVERSION_TLSv1_2)
        if ca_cert:
            con.setopt(pycurl.CAINFO, ca_cert)
        # Who signed the certificate is checked as soon as we know who should have;
        # its name, only if the admin asked for it
        con.setopt(pycurl.SSL_VERIFYPEER, 1 if strong_ssl or ca_cert else 0)
        con.setopt(pycurl.SSL_VERIFYHOST, 2 if strong_ssl else 0)

        return con
    
    
    def __perform(self, con):
        """Run the prepared request and return the body of the answer.

        :raise HTTPException: if there is no answer, or if it is not a 200
        """
        response = BytesIO()
        con.setopt(pycurl.WRITEFUNCTION, response.write)
        error = None
        exception_class = HTTPException
        try:
            con.perform()
        except pycurl.error as exp:
            error = exp
            if exp.args[0] == pycurl.E_COULDNT_RESOLVE_HOST \
                    or exp.args[0] == pycurl.E_COULDNT_CONNECT \
                    and con.getinfo(pycurl.OS_ERRNO) == errno.ECONNREFUSED:
                exception_class = HTTPNobodyThere
            elif exp.args[0] == pycurl.E_ABORTED_BY_CALLBACK:
                exception_class = HTTPAbandoned
        # Do NOT close the connection, we want a keep alive
        code = con.getinfo(pycurl.HTTP_CODE)
        if code == 200 and error is None:
            return response.getvalue()
        if code == 503:
            exception_class = HTTPNotReady
        if code == 401 and self.to_daemon:
            exception_class = HTTPSecretRefused
            error = '401, it refuses our shared secret'
            if _refusals.allows(self.uri):
                logger.error("The daemon at %s refuses our shared secret (error 401): both "
                             "sides need the same one. The log of each daemon tells what is "
                             "wrong, the command shinken-secret creates or checks the file",
                             self.uri)
        elif error is None:
            logger.error("There was a critical error : %s",
                         response.getvalue().decode("utf-8", "replace"))
            error = code
        raise exception_class('Connection error to %s : %s' % (self.uri, error))


    # Try to get an URI path
    def get(self, path, args={}, wait='short'):
        c = self.get_con
        c.setopt(c.POST, 0)
        c.setopt(pycurl.HTTPGET, 1)
        
        # For the TIMEOUT, it will depends if we are waiting for a long query or not
        # long:data_timeout, like for huge broks receptions
        # short:timeout, like for just "ok" connection
        if wait == 'short':
            c.setopt(c.TIMEOUT, self.timeout)
        else:
            c.setopt(c.TIMEOUT, self.data_timeout)
        
        # An empty query is useless, and nothing says whether libcurl sends its "?"
        c.setopt(c.URL, self.uri + path + ('?' + urlencode(args) if args else ''))
        c.setopt(c.VERBOSE, 0)
        # Manage special return of pycurl
        payload = self.__perform(c)
        try:
            return json.loads(payload.decode("utf-8").replace('\\/', '/'))
        except (UnicodeDecodeError, ValueError):
            # Raw endpoints transport compressed, base64-encoded payloads.
            return payload
    
    
    # Try to get an URI path
    def post(self, path, args, wait='short'):
        size = 0
        # Take args, pickle them and then compress the result
        encoded_args = {}
        for (k, v) in args.items():
            encoded_args[k] = base64.b64encode(
                zlib.compress(pickle.dumps(v), 2)
            ).decode("ascii")
            size += len(encoded_args[k])
        # Ok go for it!
        
        c = self.post_con
        c.setopt(pycurl.HTTPGET, 0)
        c.setopt(c.POST, 1)
        
        # For the TIMEOUT, it will depends if we are waiting for a long query or not
        # long:data_timeout, like for huge broks receptions
        # short:timeout, like for just "ok" connection
        if wait == 'short':
            c.setopt(c.TIMEOUT, self.timeout)
        else:
            c.setopt(c.TIMEOUT, self.data_timeout)
        # if proxy:
        #    c.setopt(c.PROXY, proxy)
        c.setopt(c.URL, str(self.uri + path))
        c.setopt(c.VERBOSE, 0)
        # The same bytes are sent in both cases
        if hasattr(pycurl, 'CurlMime'):
            with pycurl.CurlMime(c) as form:
                for (k, v) in encoded_args.items():
                    form.add_field(k, v)
                c.setopt(pycurl.MIMEPOST, form)
                return self.__perform(c).decode("utf-8", "replace")
        # Before pycurl 7.47. The newer ones announce the end of HTTPPOST at each call
        c.setopt(c.HTTPPOST, list(encoded_args.items()))
        return self.__perform(c).decode("utf-8", "replace")
    
    
    # Try to get an URI path
    def put(self, path, v, wait='short'):
        
        c = self.put_con
        if isinstance(v, str):
            v = v.encode("utf-8")
        filesize = len(v)
        f = BytesIO(v)
        
        c.setopt(pycurl.INFILESIZE, filesize)
        c.setopt(pycurl.PUT, 1)
        c.setopt(pycurl.READFUNCTION, FileReader(f).read_callback)
        
        # For the TIMEOUT, it will depends if we are waiting for a long query or not
        # long:data_timeout, like for huge broks receptions
        # short:timeout, like for just "ok" connection
        if wait == 'short':
            c.setopt(c.TIMEOUT, self.timeout)
        else:
            c.setopt(c.TIMEOUT, self.data_timeout)
        # if proxy:
        #    c.setopt(c.PROXY, proxy)
        # Pycurl want a list of tuple as args
        c.setopt(c.URL, str(self.uri + path))
        c.setopt(c.VERBOSE, 0)
        return self.__perform(c).decode("utf-8", "replace")
