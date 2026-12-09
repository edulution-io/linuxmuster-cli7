# linbo

Manage LINBO images and groups.

## Usage

```
lmncli linbo COMMAND [OPTIONS]
```

## Commands

### `groups`

List LINBO groups (`start.conf.*` files under `/srv/linbo`) and the number of devices assigned to each.

| Option | Description |
|---|---|
| `--school`, `-s` | Target school (default: `default-school`) |

```
lmncli linbo groups --school default-school
```

### `images`

List all available LINBO images: size, backups, and differential image info.

```
lmncli linbo images
```

### `lastsync`

Display the last synchronisation date of all devices, or only those in GROUP.

| Option | Description |
|---|---|
| `GROUP` (argument, optional) | Restrict to a single LINBO group |
| `--school`, `-s` | Accepted but currently has no effect on the result |

```
lmncli linbo lastsync win10
```

### `drivers`

Manage Windows driver profiles: which drivers a client model gets after a sync of a LINBO image. A profile is a folder below `/srv/linbo/drivers` with a `match.conf` (DMI vendor and product) and the driver files. Profiles are server-wide, not per school; the hardware inventory is per school.

Clients are matched like LINBO does it at sync time: the vendor is equal (or `*`), and the client's product name contains the profile's product (or it is `*`), both case-sensitive. For Lenovo the product name is the machine type model (e.g. `21L4S00P00`), which differs per configuration; a profile with the machine type `21L4` matches all of them.

The hardware inventory comes from the `<host>_hwinfo.gz` a client uploads to `/var/log/linuxmuster/linbo` when it boots LINBO.

| Command | Description |
|---|---|
| `models` | Client models of the hardware inventory: vendor, product, version, number of hosts, matching profile and its image |
| `profiles` | All profiles with their match and image |
| `show PROFILE` | One profile, its path, image and the hosts of the inventory it matches |
| `status [HOST]` | What each client reported at its last sync of an image with driver profiles, and how the installation ended in Windows |
| `create PROFILE` | Create a profile from `--from-host HOST`, or from `--vendor` and `--product`; asks before creating |
| `match PROFILE --vendor V --product P` | Change the vendor and product a profile matches; asks first if the profile is assigned to an image, showing how many clients match before and after |
| `assign PROFILE IMAGE` | Assign a profile to an image; clients get its drivers at their next sync. Asks first if this moves the profile away from another image, whose clients lose the drivers at their next sync |
| `unassign PROFILE` | Remove a profile's image assignment; asks first, as the clients of the image lose the drivers at their next sync |
| `delete PROFILE` | Delete an unassigned profile with its driver files; asks before deleting |

| Option | Description |
|---|---|
| `--school`, `-s` | `models`, `show`, `create`, `match`, `status`: school of the clients (default: `default-school`) |
| `--from-host` | `create`: take vendor and product from this client's inventory; for Lenovo the machine type |
| `--vendor`, `--product` | `create`: override or replace the values from `--from-host`; `match`: the new values |
| `--yes`, `-y` | `create`, `match`, `assign`, `unassign`, `delete`: do not ask for confirmation |

```
lmncli linbo drivers models
lmncli linbo drivers create lenovo-l14g5 --from-host r101-pc01
# copy the drivers to /srv/linbo/drivers/lenovo-l14g5/
lmncli linbo drivers assign lenovo-l14g5 win11
```

#### `drivers status`

After every sync of an image with driver profiles, a client reports what it staged to `/var/log/linuxmuster/linbo/<host>_drivers.status`, and at the following sync how the installation of those drivers ended in Windows to `<host>_drivers-install.status`. `status` shows the latest report per client and image:

| Column | Description |
|---|---|
| `Synced` | Time of the sync, by the client's clock |
| `Result` | `staged`, `no-match` (no profile matches the model), `no-inf` (matching profiles without INF files), `failed`, `cleanup` (the image has no profiles any more, old drivers were removed), `not-windows` |
| `Profiles`, `INF` | Matched profiles and number of staged INF files |
| `Install` | What installs the drivers: `task` at the next Windows start, `runonce` at the next administrator logon, `none` nothing |
| `Windows` | `installed`, `no-change` (pnputil exit code 259), `failed (exit code)`, `not-run`, or `-` before the first report |
| `RC` | Exit status of the client's driver step |
| `Current` | `no` if the image was synced again later without the driver step, e.g. by an older LINBO |

LINBO reads the Windows result at the start of the next sync, which stages the drivers again, so `Windows` usually describes the staging before the one in the row. `not-run` means the installation did not finish before that sync: Windows was not started, nobody with administrator rights logged on for the RunOnce fallback, or the startup task refused to run it. Rows with a failure, a non-zero `RC` or staged drivers that nothing installs are red; `no-match`, `no-inf`, `not-windows`, `not-run` and outdated rows are yellow.

```
lmncli linbo drivers status
lmncli --csv linbo drivers status r101-pc01
```
