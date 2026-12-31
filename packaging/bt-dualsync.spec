Name: bt-dualsync
Version: %{app_version}
Release: 1
Summary: Sync Bluetooth pairing keys between Windows and Linux
License: LicenseRef-MITNC-1.0
BuildArch: noarch
Requires: python3 >= 3.10
Requires: bluez
Requires: chntpw

%description
Terminal tool for syncing Bluetooth Classic and BLE pairing keys on dual-boot systems.

%install
mkdir -p %{buildroot}
cp -a %{payload}/usr %{buildroot}/

%files
/usr/bin/bt-dualsync
/usr/share/bt-dualsync
%license /usr/share/licenses/bt-dualsync/LICENSE
