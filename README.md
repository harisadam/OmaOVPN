# OmaOVPN

OmaOVPN switches OpenVPN profiles on and off from the Omarchy bar, backed by openvpn3.

![OmaOVPN panel showing a connected profile in the Omarchy bar](assets/screenshot.png)

## Requirements

This plugin requires:
- `openvpn3` - OpenVPN 3 client
- `python-dbus` - Python bindings for D-Bus

## Usage

Drop `.ovpn` configuration files into `~/.config/omarchy/openvpn` to manage them through the plugin.

## Configuration

The plugin watches a folder for OpenVPN profile configurations:

- **Config folder** (default: `~/.config/omarchy/openvpn`) - Directory where `.ovpn` files are stored
- **Refresh interval** (default: 5 seconds, range 2–60) - How often to check for profile changes

## Behavior

### Profile Management

The watched folder is the source of truth for which profiles should exist. The plugin only ever modifies or removes the openvpn3 profiles it has imported (tagged `aac.openvpn`). When you remove a `.ovpn` file from the folder, the plugin removes the corresponding openvpn3 profile. Profiles that were imported to openvpn3 outside of this plugin (without the `aac.openvpn` tag) remain invisible and untouched.

### Profile Support

- **Certificate-only profiles** - Fully supported
- **Credential-requiring profiles** - Flagged and reported rather than prompted for credentials; half-started sessions are torn down

### Tunnels

- Only one session can be active at a time; connecting to a new profile will disconnect the currently active profile
- Disabling the plugin does not automatically disconnect an active tunnel
