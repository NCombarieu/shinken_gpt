'''shinken.satellitelink is deprecated. Please use shinken.objects.satellitelink now.'''

from shinken.old_daemon_link import make_deprecated_daemon_link

from shinken.objects import satellitelink

make_deprecated_daemon_link(satellitelink)
