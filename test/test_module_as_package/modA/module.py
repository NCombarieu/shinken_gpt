from shinken.basemodule import BaseModule

from .helpers import X as helpers_X  # noqa: F401 (read by the test)

properties = {
    'daemons': ['broker', 'scheduler'],
    'type': 'modA',
    'external': False,
    'phases': ['running'],
}


def get_instance(plugin):
    return ThisModule(plugin)


class ThisModule(BaseModule):
    pass


expected_helpers_X = 'A'
