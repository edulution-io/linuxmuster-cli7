import typer
from typing_extensions import Annotated

from rich.console import Console
from rich.table import Table
from linuxmusterTools.linbo import (
    DriverProfileExistsError,
    LinboDriverManager,
    LinboDriverStatusManager,
    LinboHardwareInventoryManager,
    LinboImageManager,
    profile_matches,
    suggest_match,
)
from .state import state
from .format import printf


console = Console(emoji=False)
app = typer.Typer(help="Manage Windows driver profiles for LINBO images.")

SchoolOption = Annotated[str, typer.Option("--school", "-s")]
YesOption = Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")]


def _fail(message):
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


def _dmi_value(dmi, field):
    value = dmi.get(field)
    return value.strip() if isinstance(value, str) else ""


def _inventories(school):
    try:
        return LinboHardwareInventoryManager(school=school).list()
    except ValueError as e:
        _fail(str(e))


def _image_label(manager, profile_name):
    """Return a profile's assigned image for display, "-" if it has none.

    A broken image.conf is reported instead of aborting a whole listing.
    """

    try:
        return manager.get_driver_profile_image(profile_name) or "-"
    except (FileNotFoundError, ValueError) as e:
        typer.secho(f"{profile_name}: {e}", fg=typer.colors.YELLOW, err=True)
        return "(invalid)"


def _profile_images(profiles):
    """Map each profile name to its image label."""

    manager = LinboImageManager()
    return {profile["name"]: _image_label(manager, profile["name"]) for profile in profiles}


def _matching_hosts(match, inventories):
    return [
        inventory["hostname"]
        for inventory in inventories
        if profile_matches(
            match,
            _dmi_value(inventory.get("dmi") or {}, "vendor"),
            _dmi_value(inventory.get("dmi") or {}, "product"),
        )
    ]


def _print_table(table, data):
    if state.format:
        printf.format(data)
    else:
        console.print(table)


@app.command(help="List the client models of the hardware inventory and the driver profiles matching them.")
def models(school: SchoolOption = 'default-school'):
    inventories = _inventories(school)
    profiles = LinboDriverManager().list_profiles()
    images = _profile_images(profiles)

    found = {}
    skipped = 0
    for inventory in inventories:
        dmi = inventory.get("dmi") or {}
        vendor = _dmi_value(dmi, "vendor")
        product = _dmi_value(dmi, "product")
        if not vendor or not product:
            skipped += 1
            continue
        model = found.setdefault((vendor, product), {"version": "", "hosts": 0})
        model["hosts"] += 1
        model["version"] = model["version"] or _dmi_value(dmi, "version")

    table = Table(show_lines=True)
    table.add_column("Vendor", style="green")
    table.add_column("Product", style="green")
    table.add_column("Version", style="cyan")
    table.add_column("Hosts", style="cyan")
    table.add_column("Profile", style="bright_magenta")
    table.add_column("Image", style="cyan")

    data = [[c.header for c in table.columns]]
    for (vendor, product), model in sorted(found.items(), key=lambda item: (item[0][0].casefold(), item[0][1])):
        matching = [
            profile["name"]
            for profile in profiles
            if profile_matches(profile["matchConf"], vendor, product)
        ]
        profile_names = ", ".join(matching) or "-"
        image_names = ", ".join(images[name] for name in matching) or "-"
        row = [vendor, product, model["version"] or "-", str(model["hosts"]), profile_names, image_names]
        table.add_row(*row)
        data.append(row)

    _print_table(table, data)

    if not state.format:
        if not inventories:
            typer.echo("No hardware inventory found. A client uploads it when it boots LINBO.")
        if skipped:
            typer.secho(f"{skipped} clients without DMI vendor and product skipped.", fg=typer.colors.YELLOW)


@app.command(help="List all driver profiles with their match and image.")
def profiles():
    profile_list = LinboDriverManager().list_profiles()
    images = _profile_images(profile_list)

    table = Table(show_lines=True)
    table.add_column("Profile", style="green")
    table.add_column("Vendor", style="cyan")
    table.add_column("Product", style="cyan")
    table.add_column("Image", style="bright_magenta")

    data = [[c.header for c in table.columns]]
    for profile in profile_list:
        match = profile["matchConf"]
        row = [profile["name"], match["vendor"], match["product"], images[profile["name"]]]
        table.add_row(*row)
        data.append(row)

    _print_table(table, data)


@app.command(help="Show a driver profile and the clients of the hardware inventory it matches.")
def show(
        profile: Annotated[str, typer.Argument(help="Name of the driver profile")],
        school: SchoolOption = 'default-school',
        ):
    try:
        details = LinboDriverManager().get_profile(profile)
    except ValueError as e:
        _fail(str(e))
    if details is None:
        _fail(f"Driver profile {profile} not found.")

    image = _image_label(LinboImageManager(), details["name"])
    hosts = _matching_hosts(details["matchConf"], _inventories(school))

    table = Table(show_header=False, show_lines=True)
    table.add_column("Field", style="green")
    table.add_column("Value", style="cyan")

    rows = [
        ["Profile", details["name"]],
        ["Path", details["path"]],
        ["Vendor", details["matchConf"]["vendor"]],
        ["Product", details["matchConf"]["product"]],
        ["Image", image],
        [f"Matching hosts ({school})", ", ".join(hosts) or "-"],
    ]
    for row in rows:
        table.add_row(*row)

    _print_table(table, rows)


def _synced(timestamp):
    """Format a LINBO timestamp (YYYYmmddHHMM, server time) for display."""

    return f"{timestamp[:4]}-{timestamp[4:6]}-{timestamp[6:8]} {timestamp[8:10]}:{timestamp[10:12]}"


def _windows_label(windows):
    """Format how the driver installation ended in Windows."""

    if windows is None:
        return "-"
    if windows["result"] == "failed" and windows["rc"] is not None:
        return f"failed ({windows['rc']})"
    return windows["result"]


def _status_style(entry):
    windows = (entry.get("windows") or {}).get("result")
    if (
        entry["result"] == "failed"
        or entry["rc"] != 0
        or (entry["result"] == "staged" and entry["install"] == "none")
        or windows == "failed"
    ):
        return "red"
    if (
        entry["result"] in ("no-match", "no-inf", "not-windows")
        or entry["current"] is False
        or windows == "not-run"
    ):
        return "yellow"
    return None


@app.command(help="Show what each client reported about its drivers at its last sync of an image with driver profiles. Windows is how the installation of the drivers staged before ended in Windows, read at the following sync.")
def status(
        host: Annotated[str, typer.Argument(help="Only this client")] = '',
        school: SchoolOption = 'default-school',
        ):
    try:
        manager = LinboDriverStatusManager(school=school)
        if host:
            entries = manager.get(host)
            if entries is None:
                _fail(f"{host} is not a LINBO client of {school}.")
        else:
            entries = manager.list()
    except ValueError as e:
        _fail(str(e))

    table = Table(show_lines=True)
    table.add_column("Host", style="green")
    table.add_column("Image", style="cyan")
    table.add_column("Synced", style="cyan")
    table.add_column("Result")
    table.add_column("Profiles", style="bright_magenta")
    table.add_column("INF", style="cyan")
    table.add_column("Install", style="cyan")
    table.add_column("Windows", style="cyan")
    table.add_column("RC", style="cyan")
    table.add_column("Current", style="cyan")

    data = [[c.header for c in table.columns]]
    for entry in sorted(entries, key=lambda e: (e["hostname"].casefold(), e["image"])):
        current = {True: "yes", False: "no", None: "?"}[entry["current"]]
        row = [
            entry["hostname"],
            entry["image"],
            _synced(entry["timestamp"]),
            entry["result"],
            ", ".join(entry["profiles"]) or "-",
            str(entry["infCount"]),
            entry["install"] or "-",
            _windows_label(entry.get("windows")),
            str(entry["rc"]),
            current,
        ]
        style = _status_style(entry)
        table.add_row(*row, style=style)
        data.append(row)

    _print_table(table, data)

    if not state.format and not entries:
        if host:
            typer.echo(f"{host} has not reported a driver status yet.")
        else:
            typer.echo("No client has reported a driver status yet. LINBO reports it after syncing an image with driver profiles.")
    if not state.format and any((entry.get("windows") or {}).get("result") == "not-run" for entry in entries):
        typer.secho("Windows = not-run: the installer did not finish before the next sync. Windows was not started, the RunOnce fallback found no administrator logon, or the startup task refused to run it.", fg=typer.colors.YELLOW)
    if not state.format and any(entry["current"] is False for entry in entries):
        typer.secho("Current = no: the client has synced the image again since, without reporting its drivers (older LINBO or no driver hook).", fg=typer.colors.YELLOW)


@app.command(help="Create a driver profile, from a client's hardware inventory or from a given vendor and product.")
def create(
        profile: Annotated[str, typer.Argument(help="Name of the new driver profile")],
        from_host: Annotated[str, typer.Option("--from-host", help="Take vendor and product from this client's hardware inventory")] = '',
        vendor: Annotated[str, typer.Option("--vendor", help="DMI vendor, exact (sys_vendor)")] = '',
        product: Annotated[str, typer.Option("--product", help="Part of the DMI product name (product_name)")] = '',
        school: SchoolOption = 'default-school',
        yes: YesOption = False,
        ):
    shortened_from = ''
    if from_host:
        try:
            inventory = LinboHardwareInventoryManager(school=school).get(from_host)
        except ValueError as e:
            _fail(str(e))
        if inventory is None:
            _fail(f"No hardware inventory for {from_host}. A client uploads it when it boots LINBO.")
        try:
            suggestion = suggest_match(inventory.get("dmi"))
        except ValueError as e:
            _fail(f"{from_host}: {e}")
        reported = _dmi_value(inventory["dmi"], "product")
        if not product and suggestion["product"] != reported:
            shortened_from = reported
        vendor = vendor or suggestion["vendor"]
        product = product or suggestion["product"]
    elif not vendor or not product:
        _fail("Give --from-host, or both --vendor and --product.")

    origin = f" (from {from_host})" if from_host else ""
    typer.echo(f"Driver profile {profile}: vendor = {vendor}, product = {product}{origin}")
    if shortened_from:
        typer.echo(f"{product} is the Lenovo machine type of {shortened_from}; it matches all its configurations.")
    hosts = _matching_hosts({"vendor": vendor.strip(), "product": product.strip()}, _inventories(school))
    typer.echo(f"Matches {len(hosts)} clients in the hardware inventory of {school}.")

    if not yes:
        typer.confirm("Create this driver profile?", abort=True)

    try:
        created = LinboDriverManager().create_profile(profile, vendor, product)
    except (DriverProfileExistsError, PermissionError, ValueError) as e:
        _fail(str(e))

    typer.secho(f"Driver profile {created['name']} created.", fg=typer.colors.GREEN)
    typer.echo(f"Copy the drivers to {created['path']}/, then run: lmncli linbo drivers assign {created['name']} <image>")


@app.command(help="Change the vendor and product a driver profile matches.")
def match(
        profile: Annotated[str, typer.Argument(help="Name of the driver profile")],
        vendor: Annotated[str, typer.Option("--vendor", help="DMI vendor, exact (sys_vendor)")],
        product: Annotated[str, typer.Option("--product", help="Part of the DMI product name (product_name)")],
        ):
    try:
        updated = LinboDriverManager().update_match(profile, vendor, product)
    except (FileNotFoundError, PermissionError, ValueError) as e:
        _fail(str(e))

    new_match = updated["matchConf"]
    typer.secho(
        f"Driver profile {updated['name']} now matches vendor = {new_match['vendor']}, product = {new_match['product']}.",
        fg=typer.colors.GREEN,
    )


@app.command(help="Assign a driver profile to an image; clients get its drivers at their next sync.")
def assign(
        profile: Annotated[str, typer.Argument(help="Name of the driver profile")],
        image: Annotated[str, typer.Argument(help="Name of the LINBO image")],
        ):
    manager = LinboImageManager()
    try:
        previous = manager.get_driver_profile_image(profile)
        result = manager.assign_driver_profile(profile, image)
    except (FileNotFoundError, PermissionError, ValueError) as e:
        _fail(str(e))

    moved = f" (moved from {previous})" if previous and previous != result["image"] else ""
    typer.secho(f"Driver profile {result['profile']} assigned to image {result['image']}{moved}.", fg=typer.colors.GREEN)


@app.command(help="Remove a driver profile's image assignment.")
def unassign(profile: Annotated[str, typer.Argument(help="Name of the driver profile")]):
    manager = LinboImageManager()
    try:
        previous = manager.get_driver_profile_image(profile)
        result = manager.unassign_driver_profile(profile)
    except (FileNotFoundError, PermissionError, ValueError) as e:
        _fail(str(e))

    if previous:
        typer.secho(f"Driver profile {result['profile']} removed from image {previous}.", fg=typer.colors.GREEN)
    else:
        typer.echo(f"Driver profile {result['profile']} was not assigned to an image.")


@app.command(help="Delete an unassigned driver profile together with its driver files.")
def delete(
        profile: Annotated[str, typer.Argument(help="Name of the driver profile")],
        yes: YesOption = False,
        ):
    if not yes:
        typer.confirm(f"Delete driver profile {profile} with all its driver files?", abort=True)

    try:
        deleted = LinboDriverManager().delete_profile(profile)
    except (PermissionError, ValueError) as e:
        _fail(str(e))
    if not deleted:
        _fail(f"Driver profile {profile} not found.")

    typer.secho(f"Driver profile {profile} deleted.", fg=typer.colors.GREEN)
