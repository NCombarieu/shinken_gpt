# rpm packages of Shinken: one common package and one package for each daemon.
# How to build them: packaging/README.md. The files come from packaging/stage.sh
# and are given to the packages by debian/*.install, as in the deb packages.

# The packages contain a Python environment made for the Python of the
# distribution, 3.11 or more. The one of EL 9 is 3.9: another package is used.
%if 0%{?rhel} == 9
%global python_package python3.12
%else
%global python_package python3
%endif
%global python %{_bindir}/%{python_package}
%global python_version %(%{python} -c 'import sys; print("{}.{}".format(*sys.version_info))' 2>/dev/null || echo 0)

%global lib /usr/lib/shinken
%global daemons arbiter scheduler poller reactionner broker receiver

# Nothing is compiled here: the binary libraries come from the wheels, already
# stripped. They bring the libraries that they need, whose names must be neither
# offered nor required.
%global debug_package %{nil}
%global _build_id_links none
%global __os_install_post %{nil}
%global __provides_exclude_from ^%{lib}/.*$
%global __requires_exclude_from ^%{lib}/.*$

Name:           shinken
Version:        2.4.3
Release:        1%{?dist}
Summary:        Monitoring framework compatible with Nagios: common files
License:        AGPL-3.0-or-later
URL:            https://github.com/NCombarieu/shinken_gpt
Source0:        %{name}-%{version}.tar.gz

BuildRequires:  %{python_package}
BuildRequires:  systemd-rpm-macros
# The libraries are installed for this version of Python only
Requires:       %{python_package}
Requires:       python(abi) = %{python_version}
Requires(pre):  systemd
Requires(post): systemd
%{?systemd_requires}
Suggests:       openssl

%description
Shinken checks hosts and services with the plugins of Nagios, reads its
configuration files, and shares the work between six daemons on one or many
machines.

This package contains the code, its Python libraries, the modules, the scripts,
the account of the daemons, and the secret that they share, created by the
installation. It starts nothing: each daemon is in its own package.

%package arbiter
Summary:        Monitoring framework compatible with Nagios: arbiter
BuildArch:      noarch
Requires:       %{name} = %{version}-%{release}
%{?systemd_requires}

%description arbiter
The arbiter reads the configuration, cuts it into parts and sends them to the
other daemons. This package contains the configuration in /etc/shinken: one
machine needs it, two with a spare arbiter.

%package scheduler
Summary:        Monitoring framework compatible with Nagios: scheduler
BuildArch:      noarch
Requires:       %{name} = %{version}-%{release}
%{?systemd_requires}

%description scheduler
The scheduler plans the checks and the notifications of its hosts and services,
and computes their states.

%package poller
Summary:        Monitoring framework compatible with Nagios: poller
BuildArch:      noarch
Requires:       %{name} = %{version}-%{release}
%{?systemd_requires}
# In EPEL, which must be enabled. These ones are used by the configuration of the
# package, the others are useful to most of the sites.
Requires:       nagios-plugins-disk
Requires:       nagios-plugins-http
Requires:       nagios-plugins-load
Requires:       nagios-plugins-ping
Requires:       nagios-plugins-tcp
# check_load runs uptime, but its package does not ask for it
Requires:       procps-ng
Recommends:     nagios-plugins-all
Recommends:     nagios-plugins-nrpe
Suggests:       sudo

%description poller
The poller runs the checks that the schedulers give, with the monitoring
plugins.

%package reactionner
Summary:        Monitoring framework compatible with Nagios: reactionner
BuildArch:      noarch
Requires:       %{name} = %{version}-%{release}
%{?systemd_requires}

%description reactionner
The reactionner sends the notifications and runs the event handlers.

%package broker
Summary:        Monitoring framework compatible with Nagios: broker
BuildArch:      noarch
Requires:       %{name} = %{version}-%{release}
%{?systemd_requires}

%description broker
The broker gives the data of the monitoring to its modules: Livestatus for the
web interfaces, history of the states, status page.

%package receiver
Summary:        Monitoring framework compatible with Nagios: receiver
BuildArch:      noarch
Requires:       %{name} = %{version}-%{release}
%{?systemd_requires}

%description receiver
The receiver takes the passive check results and the external commands, near
the machines which send them.

%prep
%setup -q

%build
# Done by %%install: packaging/stage.sh is the same program for the two formats

%install
packaging/stage.sh --root %{buildroot} --python %{python} --version %{version} \
    --plugins-dir %{_libdir}/nagios/plugins --unit-dir %{_unitdir} --without-check-icmp
packaging/rpm/file-list.sh %{buildroot} <debian/shinken.install >shinken.files
for daemon in %{daemons}; do
    packaging/rpm/file-list.sh %{buildroot} <debian/shinken-$daemon.install >$daemon.files
done

%pre
# The same lines as /usr/lib/sysusers.d/shinken.conf, which is not there yet: the
# files that belong to the account come after it
systemd-sysusers --replace=/usr/lib/sysusers.d/shinken.conf - <<'EOF' || :
u shinken - "Shinken monitoring" /var/lib/shinken /usr/sbin/nologin
EOF

%post
systemd-tmpfiles --create shinken.conf || :
# The daemons only answer the requests that carry this secret. A file already
# there is the one of the other machines: never replaced. It is not a file of the
# package: neither the upgrades nor the removal touch it.
if [ ! -e /etc/shinken/shared_secret ]; then
    shinken-secret create --file /etc/shinken/shared_secret --group shinken >/dev/null || :
fi
%systemd_post shinken.target

%preun
%systemd_preun shinken.target

%postun
%systemd_postun shinken.target

%files -f shinken.files
%license COPYING
%doc packaging/README.md doc/exploitation/14-installation-native.md
# The configuration contains passwords: for root and the daemons only
%dir %attr(0750,root,shinken) /etc/shinken
%dir %attr(0750,root,shinken) /etc/shinken/certs
%dir /etc/shinken/daemons
%dir %attr(0750,shinken,shinken) /var/lib/shinken
%dir %attr(0750,shinken,shinken) /var/log/shinken

%files arbiter -f arbiter.files

%post arbiter
%systemd_post shinken-arbiter.service

%preun arbiter
%systemd_preun shinken-arbiter.service

%postun arbiter
%systemd_postun_with_restart shinken-arbiter.service

%files scheduler -f scheduler.files

%post scheduler
%systemd_post shinken-scheduler.service

%preun scheduler
%systemd_preun shinken-scheduler.service

%postun scheduler
%systemd_postun_with_restart shinken-scheduler.service

%files poller -f poller.files

%post poller
%systemd_post shinken-poller.service

%preun poller
%systemd_preun shinken-poller.service

%postun poller
%systemd_postun_with_restart shinken-poller.service

%files reactionner -f reactionner.files

%post reactionner
%systemd_post shinken-reactionner.service

%preun reactionner
%systemd_preun shinken-reactionner.service

%postun reactionner
%systemd_postun_with_restart shinken-reactionner.service

%files broker -f broker.files

%post broker
%systemd_post shinken-broker.service

%preun broker
%systemd_preun shinken-broker.service

%postun broker
%systemd_postun_with_restart shinken-broker.service

%files receiver -f receiver.files

%post receiver
%systemd_post shinken-receiver.service

%preun receiver
%systemd_preun shinken-receiver.service

%postun receiver
%systemd_postun_with_restart shinken-receiver.service

%changelog
* Wed Dec 23 2026 Shinken Developers <shinken-devel@lists.sourceforge.net> - 2.4.3-1
- Python 3 version, one common package and one package for each daemon
