import pytest

import linuxmusterTools.lmnfile.lmnfile as lmnfile_module
from linuxmusterTools.linbo import LinboDriverManager

from linuxmusterCli.typers import linbo, linbo_drivers
from linuxmusterCli.typers.state import state


# Driver profiles go through the real LinboDriverManager in a temporary
# directory. The hardware inventory and the image groups are faked: they read
# /var/log/linuxmuster/linbo, devices.csv and /srv/linbo.


def inventory(hostname, vendor, product, version=None):
    return {
        "hostname": hostname,
        "school": "default-school",
        "room": None,
        "group": None,
        "mac": None,
        "ip": None,
        "capturedAt": None,
        "dmi": {"vendor": vendor, "product": product, "version": version},
    }


class FakeInventoryManager:
    """Stand-in for LinboHardwareInventoryManager."""

    inventories = []
    school = None

    def __init__(self, school="default-school"):
        FakeInventoryManager.school = school

    def list(self):
        return list(self.inventories)

    def get(self, hostname):
        return next((i for i in self.inventories if i["hostname"] == hostname), None)


class FakeImageManager:
    """Stand-in for LinboImageManager's driver assignment methods."""

    images = {"win10", "win11"}
    assignments = {}

    def get_driver_profile_image(self, profile):
        return self.assignments.get(profile)

    def get_image_driver_profiles(self, image):
        if image not in self.images:
            raise FileNotFoundError(f"LINBO image not found: {image}")
        return sorted(p for p, i in self.assignments.items() if i == image)

    def assign_driver_profile(self, profile, image):
        if image not in self.images:
            raise FileNotFoundError(f"LINBO image not found: {image}")
        self.assignments[profile] = image
        return {"profile": profile, "image": image}

    def unassign_driver_profile(self, profile):
        self.assignments.pop(profile, None)
        return {"profile": profile, "image": None}


def assert_fails_cleanly(result, message):
    """The command printed the message and exited, without a traceback."""

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit), result.exception
    assert message in result.output


@pytest.fixture
def drivers(monkeypatch, tmp_path):
    """Return the driver manager the CLI writes through."""

    base = tmp_path / "drivers"
    monkeypatch.setattr(lmnfile_module, "ALLOWED_PATHS", [str(tmp_path)])
    monkeypatch.setattr(linbo_drivers, "LinboDriverManager", lambda: LinboDriverManager(base))
    monkeypatch.setattr(linbo_drivers, "LinboHardwareInventoryManager", FakeInventoryManager)
    monkeypatch.setattr(linbo_drivers, "LinboImageManager", FakeImageManager)
    FakeInventoryManager.inventories = []
    FakeInventoryManager.school = None
    FakeImageManager.assignments = {}
    return LinboDriverManager(base)


LENOVO_ROOM = [
    inventory("r101-pc01", "LENOVO", "21L4S00P00", "ThinkPad L14 Gen 5"),
    inventory("r101-pc02", "LENOVO", "21L4S00P00", "ThinkPad L14 Gen 5"),
    inventory("r101-pc03", "LENOVO", "21L4S01X00", "ThinkPad L14 Gen 5"),
    inventory("r102-pc01", "Dell Inc.", "OptiPlex 7010", ""),
]


def test_drivers_is_a_subcommand_of_linbo(runner):
    result = runner.invoke(linbo.app, ["drivers", "--help"])

    assert result.exit_code == 0
    for command in ("models", "profiles", "show", "status", "create", "match", "assign", "unassign", "delete"):
        assert command in result.output


# --- models -----------------------------------------------------------------


class TestModels:

    def test_groups_clients_by_model_with_matching_profile_and_image(self, runner, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM
        drivers.create_profile("lenovo-l14g5", "LENOVO", "21L4")
        FakeImageManager.assignments = {"lenovo-l14g5": "win11"}
        state.format = state.csv = True

        result = runner.invoke(linbo_drivers.app, ["models"])

        assert result.exit_code == 0
        assert result.output.splitlines() == [
            "Vendor;Product;Version;Hosts;Profile;Image",
            "Dell Inc.;OptiPlex 7010;-;1;-;-",
            "LENOVO;21L4S00P00;ThinkPad L14 Gen 5;2;lenovo-l14g5;win11",
            "LENOVO;21L4S01X00;ThinkPad L14 Gen 5;1;lenovo-l14g5;win11",
        ]

    def test_unassigned_matching_profile_has_no_image(self, runner, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM[3:]
        drivers.create_profile("dell-7010", "Dell Inc.", "OptiPlex")
        state.format = state.csv = True

        result = runner.invoke(linbo_drivers.app, ["models"])

        assert "Dell Inc.;OptiPlex 7010;-;1;dell-7010;-" in result.output.splitlines()

    def test_clients_without_dmi_are_counted_as_skipped(self, runner, drivers):
        FakeInventoryManager.inventories = [
            LENOVO_ROOM[0],
            {**inventory("r103-pc01", None, None), "dmi": None},
            inventory("r103-pc02", "LENOVO", None),
        ]

        result = runner.invoke(linbo_drivers.app, ["models"])

        assert result.exit_code == 0
        assert "2 clients without DMI vendor and product skipped." in result.output

    def test_empty_inventory_explains_where_it_comes_from(self, runner, drivers):
        result = runner.invoke(linbo_drivers.app, ["models"])

        assert result.exit_code == 0
        assert "No hardware inventory found" in result.output

    def test_school_option_selects_inventory(self, runner, drivers):
        runner.invoke(linbo_drivers.app, ["models", "--school", "school2"])

        assert FakeInventoryManager.school == "school2"


# --- profiles / show ----------------------------------------------------------


def test_profiles_lists_match_and_image(runner, drivers):
    drivers.create_profile("dell-7010", "Dell Inc.", "OptiPlex 7010")
    drivers.create_profile("lenovo-l14g5", "LENOVO", "21L4")
    FakeImageManager.assignments = {"lenovo-l14g5": "win11"}
    state.format = state.raw = True

    result = runner.invoke(linbo_drivers.app, ["profiles"])

    assert result.exit_code == 0
    assert result.output.splitlines() == [
        "Profile\tVendor\tProduct\tImage",
        "dell-7010\tDell Inc.\tOptiPlex 7010\t-",
        "lenovo-l14g5\tLENOVO\t21L4\twin11",
    ]


@pytest.mark.parametrize("command", ["profiles", "models"])
def test_unreadable_profile_base_is_reported(runner, drivers, command):
    drivers.base.write_text("")

    result = runner.invoke(linbo_drivers.app, [command])

    assert_fails_cleanly(result, "Driver profile base is not a real directory")


class TestShow:

    def test_shows_match_image_and_matching_hosts(self, runner, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM
        drivers.create_profile("lenovo-l14g5", "LENOVO", "21L4")
        FakeImageManager.assignments = {"lenovo-l14g5": "win11"}
        state.format = state.csv = True

        result = runner.invoke(linbo_drivers.app, ["show", "lenovo-l14g5"])

        assert result.exit_code == 0
        lines = result.output.splitlines()
        assert "Product;21L4" in lines
        assert "Image;win11" in lines
        assert "Matching hosts (default-school);r101-pc01, r101-pc02, r101-pc03" in lines

    def test_unknown_profile_fails(self, runner, drivers):
        result = runner.invoke(linbo_drivers.app, ["show", "missing"])

        assert result.exit_code == 1
        assert "Driver profile missing not found." in result.output


# --- create -----------------------------------------------------------------


class TestCreate:

    def test_from_host_takes_lenovo_machine_type_after_confirmation(self, runner, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM

        result = runner.invoke(
            linbo_drivers.app, ["create", "lenovo-l14g5", "--from-host", "r101-pc01"], input="y\n"
        )

        assert result.exit_code == 0
        assert "vendor = LENOVO, product = 21L4 (from r101-pc01)" in result.output
        assert "21L4 is the Lenovo machine type of 21L4S00P00" in result.output
        assert "Matches 3 clients in the hardware inventory of default-school." in result.output
        assert "Driver profile lenovo-l14g5 created." in result.output
        assert drivers.get_profile("lenovo-l14g5")["matchConf"] == {"vendor": "LENOVO", "product": "21L4"}

    def test_declined_confirmation_creates_nothing(self, runner, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM

        result = runner.invoke(
            linbo_drivers.app, ["create", "lenovo-l14g5", "--from-host", "r101-pc01"], input="n\n"
        )

        assert result.exit_code == 1
        assert drivers.get_profile("lenovo-l14g5") is None

    def test_yes_skips_confirmation(self, runner, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM

        result = runner.invoke(
            linbo_drivers.app, ["create", "dell-7010", "--from-host", "r102-pc01", "--yes"]
        )

        assert result.exit_code == 0
        assert "Create this driver profile?" not in result.output
        assert drivers.get_profile("dell-7010")["matchConf"] == {
            "vendor": "Dell Inc.",
            "product": "OptiPlex 7010",
        }

    def test_product_option_overrides_the_suggestion(self, runner, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM

        result = runner.invoke(
            linbo_drivers.app,
            ["create", "l14-variant", "--from-host", "r101-pc03", "--product", "21L4S01X00", "-y"],
        )

        assert result.exit_code == 0
        assert "machine type" not in result.output
        assert "Matches 1 clients" in result.output
        assert drivers.get_profile("l14-variant")["matchConf"]["product"] == "21L4S01X00"

    def test_vendor_and_product_without_host(self, runner, drivers):
        result = runner.invoke(
            linbo_drivers.app,
            ["create", "hp-840", "--vendor", "HP", "--product", "EliteBook 840", "-y"],
        )

        assert result.exit_code == 0
        assert drivers.get_profile("hp-840")["matchConf"] == {"vendor": "HP", "product": "EliteBook 840"}

    @pytest.mark.parametrize(
        "args",
        [["create", "x"], ["create", "x", "--vendor", "HP"], ["create", "x", "--product", "840"]],
    )
    def test_needs_a_host_or_vendor_and_product(self, runner, drivers, args):
        result = runner.invoke(linbo_drivers.app, args)

        assert result.exit_code == 1
        assert "Give --from-host, or both --vendor and --product." in result.output

    def test_unknown_host_fails(self, runner, drivers):
        result = runner.invoke(linbo_drivers.app, ["create", "x", "--from-host", "r101-pc09", "-y"])

        assert result.exit_code == 1
        assert "No hardware inventory for r101-pc09" in result.output

    def test_host_without_dmi_fails(self, runner, drivers):
        FakeInventoryManager.inventories = [{**inventory("r103-pc01", None, None), "dmi": None}]

        result = runner.invoke(linbo_drivers.app, ["create", "x", "--from-host", "r103-pc01", "-y"])

        assert result.exit_code == 1
        assert "r103-pc01: The hardware inventory has no DMI vendor and product." in result.output

    def test_existing_profile_fails_before_asking(self, runner, drivers):
        drivers.create_profile("hp-840", "HP", "EliteBook 840")

        result = runner.invoke(
            linbo_drivers.app, ["create", "hp-840", "--vendor", "HP", "--product", "840"]
        )

        assert_fails_cleanly(result, "Driver profile already exists: hp-840")
        assert "Create this driver profile?" not in result.output

    def test_invalid_name_fails_before_asking(self, runner, drivers):
        result = runner.invoke(
            linbo_drivers.app, ["create", "_hp", "--vendor", "HP", "--product", "840"]
        )

        assert_fails_cleanly(result, "Profile name must start with an alphanumeric character")
        assert "Create this driver profile?" not in result.output

    def test_value_match_conf_cannot_hold_fails(self, runner, drivers):
        result = runner.invoke(
            linbo_drivers.app, ["create", "x", "--vendor", "HP", "--product", "Elite|Book", "-y"]
        )

        assert result.exit_code == 1
        assert "product contains unsupported characters." in result.output
        assert drivers.get_profile("x") is None

    def test_full_disk_is_reported(self, runner, drivers, monkeypatch):
        def full_disk(*args):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(LinboDriverManager, "_write_profile_conf", staticmethod(full_disk))

        result = runner.invoke(
            linbo_drivers.app, ["create", "hp-840", "--vendor", "HP", "--product", "840", "-y"]
        )

        assert_fails_cleanly(result, "No space left on device")
        assert drivers.get_profile("hp-840") is None


# --- match / assign / unassign ----------------------------------------------------


def test_match_replaces_vendor_and_product(runner, drivers):
    drivers.create_profile("lenovo-l14g5", "LENOVO", "21L4S00P00")

    result = runner.invoke(
        linbo_drivers.app, ["match", "lenovo-l14g5", "--vendor", "LENOVO", "--product", "21L4"]
    )

    assert result.exit_code == 0
    assert "now matches vendor = LENOVO, product = 21L4." in result.output
    assert drivers.get_profile("lenovo-l14g5")["matchConf"]["product"] == "21L4"


def test_match_of_unknown_profile_fails(runner, drivers):
    result = runner.invoke(linbo_drivers.app, ["match", "missing", "--vendor", "HP", "--product", "840"])

    assert result.exit_code == 1
    assert "Driver profile not found: missing" in result.output


class TestMatchOfAssignedProfile:

    @pytest.fixture(autouse=True)
    def assigned(self, drivers):
        FakeInventoryManager.inventories = LENOVO_ROOM
        drivers.create_profile("lenovo-l14g5", "LENOVO", "21L4S00P00")
        FakeImageManager.assignments = {"lenovo-l14g5": "win11"}

    def test_asks_with_the_clients_matching_before_and_after(self, runner, drivers):
        result = runner.invoke(
            linbo_drivers.app, ["match", "lenovo-l14g5", "--vendor", "LENOVO", "--product", "21L4"], input="y\n"
        )

        assert result.exit_code == 0
        assert "Driver profile lenovo-l14g5 is assigned to image win11" in result.output
        assert "Now: vendor = LENOVO, product = 21L4S00P00, matches 2 clients in the hardware inventory of default-school." in result.output
        assert "New: vendor = LENOVO, product = 21L4, matches 3 clients." in result.output
        assert drivers.get_profile("lenovo-l14g5")["matchConf"]["product"] == "21L4"

    def test_declined_keeps_the_match(self, runner, drivers):
        result = runner.invoke(
            linbo_drivers.app, ["match", "lenovo-l14g5", "--vendor", "LENOVO", "--product", "21L4"], input="n\n"
        )

        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert drivers.get_profile("lenovo-l14g5")["matchConf"]["product"] == "21L4S00P00"

    def test_yes_skips_the_question(self, runner, drivers):
        result = runner.invoke(
            linbo_drivers.app, ["match", "lenovo-l14g5", "--vendor", "LENOVO", "--product", "21L4", "-y"]
        )

        assert result.exit_code == 0
        assert "Change the match?" not in result.output
        assert FakeInventoryManager.school is None
        assert drivers.get_profile("lenovo-l14g5")["matchConf"]["product"] == "21L4"


class TestAssign:

    def test_assigns_profile_to_image(self, runner, drivers):
        result = runner.invoke(linbo_drivers.app, ["assign", "lenovo-l14g5", "win11"])

        assert result.exit_code == 0
        assert "Driver profile lenovo-l14g5 assigned to image win11." in result.output
        assert FakeImageManager.assignments == {"lenovo-l14g5": "win11"}

    def test_asks_before_moving_from_another_image(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win10"}

        result = runner.invoke(linbo_drivers.app, ["assign", "lenovo-l14g5", "win11"], input="y\n")

        assert result.exit_code == 0
        assert "assigned to image win10; its clients lose these drivers at their next sync." in result.output
        assert "Move it to image win11?" in result.output
        assert "assigned to image win11 (moved from win10)." in result.output

    def test_declined_move_keeps_the_assignment(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win10"}

        result = runner.invoke(linbo_drivers.app, ["assign", "lenovo-l14g5", "win11"], input="n\n")

        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert FakeImageManager.assignments == {"lenovo-l14g5": "win10"}

    def test_yes_moves_without_asking(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win10"}

        result = runner.invoke(linbo_drivers.app, ["assign", "lenovo-l14g5", "win11", "--yes"])

        assert result.exit_code == 0
        assert "Move it" not in result.output
        assert FakeImageManager.assignments == {"lenovo-l14g5": "win11"}

    def test_assigning_the_same_image_again_does_not_ask(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win11"}

        result = runner.invoke(linbo_drivers.app, ["assign", "lenovo-l14g5", "win11"])

        assert result.exit_code == 0
        assert "Move it" not in result.output

    def test_unknown_image_fails_before_asking(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win10"}

        result = runner.invoke(linbo_drivers.app, ["assign", "lenovo-l14g5", "win7"])

        assert_fails_cleanly(result, "LINBO image not found: win7")
        assert "Move it" not in result.output

    def test_unassign_asks_and_names_the_previous_image(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win11"}

        result = runner.invoke(linbo_drivers.app, ["unassign", "lenovo-l14g5"], input="y\n")

        assert result.exit_code == 0
        assert "The clients of image win11 lose the drivers of lenovo-l14g5 at their next sync." in result.output
        assert "Driver profile lenovo-l14g5 removed from image win11." in result.output
        assert FakeImageManager.assignments == {}

    def test_declined_unassign_keeps_the_assignment(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win11"}

        result = runner.invoke(linbo_drivers.app, ["unassign", "lenovo-l14g5"], input="n\n")

        assert result.exit_code == 1
        assert FakeImageManager.assignments == {"lenovo-l14g5": "win11"}

    def test_unassign_with_yes_does_not_ask(self, runner, drivers):
        FakeImageManager.assignments = {"lenovo-l14g5": "win11"}

        result = runner.invoke(linbo_drivers.app, ["unassign", "lenovo-l14g5", "-y"])

        assert result.exit_code == 0
        assert "Remove driver profile" not in result.output
        assert FakeImageManager.assignments == {}

    def test_unassign_of_unassigned_profile_says_so(self, runner, drivers):
        result = runner.invoke(linbo_drivers.app, ["unassign", "lenovo-l14g5"])

        assert result.exit_code == 0
        assert "was not assigned to an image." in result.output

    @pytest.mark.parametrize("command", [["assign", "lenovo-l14g5", "win11", "-y"], ["unassign", "lenovo-l14g5", "-y"]])
    @pytest.mark.parametrize("error", [
        RuntimeError("Driver assignment publication failed for lenovo-l14g5 (disk full); rollback was incomplete: disk full"),
        OSError(28, "No space left on device"),
    ])
    def test_failed_assignment_is_reported(self, runner, drivers, monkeypatch, command, error):
        def fail(*args):
            raise error

        FakeImageManager.assignments = {"lenovo-l14g5": "win10"}
        monkeypatch.setattr(FakeImageManager, "assign_driver_profile", fail)
        monkeypatch.setattr(FakeImageManager, "unassign_driver_profile", fail)

        result = runner.invoke(linbo_drivers.app, command)

        assert_fails_cleanly(result, str(error))


# --- delete -----------------------------------------------------------------


class TestDelete:

    def test_yes_deletes_profile_with_driver_files(self, runner, drivers):
        drivers.create_profile("hp-840", "HP", "EliteBook 840")
        (drivers.base / "hp-840" / "network.inf").write_text("")

        result = runner.invoke(linbo_drivers.app, ["delete", "hp-840", "--yes"])

        assert result.exit_code == 0
        assert "Driver profile hp-840 deleted." in result.output
        assert not (drivers.base / "hp-840").exists()

    def test_declined_confirmation_keeps_profile(self, runner, drivers):
        drivers.create_profile("hp-840", "HP", "EliteBook 840")

        result = runner.invoke(linbo_drivers.app, ["delete", "hp-840"], input="n\n")

        assert result.exit_code == 1
        assert drivers.get_profile("hp-840") is not None

    def test_assigned_profile_is_refused_before_asking(self, runner, drivers):
        drivers.create_profile("hp-840", "HP", "EliteBook 840")
        FakeImageManager.assignments = {"hp-840": "win11"}

        result = runner.invoke(linbo_drivers.app, ["delete", "hp-840"])

        assert_fails_cleanly(result, "Driver profile hp-840 is assigned to image win11; unassign it before deleting.")
        assert "Delete driver profile" not in result.output
        assert drivers.get_profile("hp-840") is not None

    def test_tools_still_refuse_an_assigned_profile(self, runner, drivers):
        drivers.create_profile("hp-840", "HP", "EliteBook 840")
        (drivers.base / "hp-840" / "image.conf").write_text("[image]\nname = win11\n")

        result = runner.invoke(linbo_drivers.app, ["delete", "hp-840", "--yes"])

        assert_fails_cleanly(result, "unassign it before deleting")
        assert drivers.get_profile("hp-840") is not None

    @pytest.mark.parametrize("name, message", [
        ("missing", "Driver profile missing not found."),
        ("_hp", "Profile name must start with an alphanumeric character"),
    ])
    def test_unknown_or_invalid_profile_fails_before_asking(self, runner, drivers, name, message):
        result = runner.invoke(linbo_drivers.app, ["delete", name])

        assert_fails_cleanly(result, message)
        assert "Delete driver profile" not in result.output

    def test_failed_removal_is_reported(self, runner, drivers, monkeypatch):
        import linuxmusterTools.linbo.drivers as drivers_module

        def io_error(path):
            raise OSError(5, "Input/output error", str(path))

        drivers.create_profile("hp-840", "HP", "EliteBook 840")
        monkeypatch.setattr(drivers_module.shutil, "rmtree", io_error)

        result = runner.invoke(linbo_drivers.app, ["delete", "hp-840", "--yes"])

        assert_fails_cleanly(result, "Input/output error")
        assert drivers.get_profile("hp-840") is not None


# --- real image groups --------------------------------------------------------
# The same commands against the real LinboImageManager in a temporary
# /srv/linbo/images, so assignments end up in image.conf and the image's
# .driverpostsync like on a server.


@pytest.fixture
def real_images(monkeypatch, drivers, tmp_path):
    import linuxmusterTools.linbo.images as images_module
    from linuxmusterTools.linbo import LinboImageManager

    images_root = tmp_path / "images"
    images_root.mkdir()
    monkeypatch.setattr(images_module, "LINBO_PATH", str(images_root))
    for name in ("win10", "win11"):
        (images_root / name).mkdir()
        (images_root / name / f"{name}.qcow2").touch()
        (images_root / name / f"{name}.qcow2.info").write_text(
            "timestamp=202612020000\n"
            f"image={name}.qcow2\n"
            "imagesize=0\n"
            "partition=/dev/sda1\n"
            "partitionsize=0\n"
        )
    monkeypatch.setattr(
        linbo_drivers, "LinboImageManager", lambda: LinboImageManager(driver_manager=drivers)
    )
    return images_root


def test_profile_lifecycle_with_real_image_groups(runner, drivers, real_images):
    dispatcher = real_images / "win11" / "win11.driverpostsync"

    result = runner.invoke(linbo_drivers.app, ["create", "hp-840", "--vendor", "HP", "--product", "840", "-y"])
    assert result.exit_code == 0

    result = runner.invoke(linbo_drivers.app, ["assign", "hp-840", "win11"])
    assert result.exit_code == 0, result.output
    assert 'linbo_driverpostsync "win11" "hp-840"' in dispatcher.read_text()

    result = runner.invoke(linbo_drivers.app, ["assign", "hp-840", "win10"], input="y\n")
    assert "Move it to image win10?" in result.output
    assert "assigned to image win10 (moved from win11)." in result.output
    assert 'linbo_driverpostsync "win10" "hp-840"' in (real_images / "win10" / "win10.driverpostsync").read_text()
    assert '"hp-840"' not in dispatcher.read_text()

    state.format = state.raw = True
    result = runner.invoke(linbo_drivers.app, ["profiles"])
    assert "hp-840\tHP\t840\twin10" in result.output.splitlines()
    state.format = state.raw = False

    result = runner.invoke(linbo_drivers.app, ["delete", "hp-840", "-y"])
    assert result.exit_code == 1
    assert "unassign it before deleting" in result.output

    result = runner.invoke(linbo_drivers.app, ["unassign", "hp-840"], input="y\n")
    assert "Driver profile hp-840 removed from image win10." in result.output
    assert '"hp-840"' not in (real_images / "win10" / "win10.driverpostsync").read_text()

    result = runner.invoke(linbo_drivers.app, ["delete", "hp-840", "-y"])
    assert result.exit_code == 0
    assert drivers.get_profile("hp-840") is None


def test_unknown_image_with_real_image_groups_fails(runner, drivers, real_images):
    drivers.create_profile("hp-840", "HP", "840")

    result = runner.invoke(linbo_drivers.app, ["assign", "hp-840", "win7"])

    assert result.exit_code == 1
    assert "LINBO image not found: win7" in result.output


def test_unknown_image_with_real_image_groups_fails_before_asking(runner, drivers, real_images):
    drivers.create_profile("hp-840", "HP", "840")
    assert runner.invoke(linbo_drivers.app, ["assign", "hp-840", "win10"]).exit_code == 0

    result = runner.invoke(linbo_drivers.app, ["assign", "hp-840", "win7"])

    assert_fails_cleanly(result, "LINBO image not found: win7")
    assert "Move it" not in result.output
    assert 'linbo_driverpostsync "win10" "hp-840"' in (real_images / "win10" / "win10.driverpostsync").read_text()


def test_assign_of_unknown_profile_with_real_image_groups_fails(runner, drivers, real_images):
    result = runner.invoke(linbo_drivers.app, ["assign", "missing", "win11"])

    assert result.exit_code == 1
    assert "Driver profile not found: missing" in result.output


def test_broken_image_conf_is_reported_not_raised(runner, drivers, real_images):
    FakeInventoryManager.inventories = [inventory("pc01", "HP", "EliteBook 840")]
    drivers.create_profile("hp-840", "HP", "840")
    drivers.create_profile("dell-7010", "Dell Inc.", "OptiPlex")
    (drivers.base / "hp-840" / "image.conf").write_text("garbage\n")
    state.format = state.csv = True

    for args, expected in (
        (["profiles"], "hp-840;HP;840;(invalid)"),
        (["models"], "HP;EliteBook 840;-;1;hp-840;(invalid)"),
        (["show", "hp-840"], "Image;(invalid)"),
    ):
        result = runner.invoke(linbo_drivers.app, args)
        assert result.exit_code == 0, result.output
        assert expected in result.output.splitlines()
        assert "hp-840: Invalid image.conf for driver profile hp-840" in result.output
    assert "dell-7010;Dell Inc.;OptiPlex;-" in runner.invoke(linbo_drivers.app, ["profiles"]).output


# --- status -------------------------------------------------------------------
# The real LinboDriverStatusManager reads status files from a temporary log
# directory; only devices.csv is faked.


def status_line(image="win11", timestamp="202612021430", **fields):
    values = {"format": "1", "result": "staged", "profiles": "hp-840", "inf": "3", "install": "task", "rc": "0"}
    values.update(fields)
    return f"{timestamp} drivers: {image} " + " ".join(f"{k}={v}" for k, v in values.items())


@pytest.fixture
def status_dir(monkeypatch, tmp_path):
    import linuxmusterTools.linbo.driver_status as status_module
    from linuxmusterTools.linbo import LinboDriverStatusManager

    log_dir = tmp_path / "log"
    log_dir.mkdir()
    # Not in alphabetical order, like a devices.csv sorted by room.
    clients = [{"hostname": "pc02"}, {"hostname": "pc01"}, {"hostname": "pc03"}]

    class FakeDevices:
        def __init__(self, school):
            pass

        def get_clients(self):
            return clients

        def get_client(self, hostname):
            return next((c for c in clients if c["hostname"] == hostname), None)

    monkeypatch.setattr(status_module, "Devices", FakeDevices)
    monkeypatch.setattr(
        linbo_drivers,
        "LinboDriverStatusManager",
        lambda school: LinboDriverStatusManager(school=school, status_dir=log_dir),
    )
    return log_dir


class TestStatus:

    def test_lists_each_client_and_image(self, runner, status_dir):
        (status_dir / "pc02_drivers.status").write_text(
            status_line("win11", profiles="lenovo-21l4,hp-840", inf="12") + "\n"
            + status_line("win10", result="no-match", profiles="-", inf="0", install="-") + "\n"
        )
        (status_dir / "pc01_drivers.status").write_text(status_line(result="failed", install="none", rc="1") + "\n")
        (status_dir / "pc01_image.status").write_text('202612021500 applied: win11.qcow2 "202601010000"\n')
        state.format = state.csv = True

        result = runner.invoke(linbo_drivers.app, ["status"])

        assert result.exit_code == 0, result.output
        assert result.output.splitlines() == [
            "Host;Image;Synced;Result;Profiles;INF;Install;Windows;RC;Current",
            "pc01;win11;2026-12-02 14:30;failed;hp-840;3;none;-;1;no",
            "pc02;win10;2026-12-02 14:30;no-match;-;0;-;-;0;?",
            "pc02;win11;2026-12-02 14:30;staged;lenovo-21l4, hp-840;12;task;-;0;?",
        ]

    @pytest.mark.parametrize("install, expected", [
        ("result=installed rc=0", "installed"),
        ("result=no-change rc=259", "no-change"),
        ("result=failed rc=5", "failed (5)"),
        ("result=failed rc=-", "failed"),
        ("result=not-run rc=-", "not-run"),
    ])
    def test_shows_how_the_installation_ended_in_windows(self, runner, status_dir, install, expected):
        (status_dir / "pc01_drivers.status").write_text(status_line(token="bbb") + "\n")
        (status_dir / "pc01_drivers-install.status").write_text(
            f"202612021400 install: win11 format=1 token=aaa {install}\n"
        )
        state.format = state.csv = True

        result = runner.invoke(linbo_drivers.app, ["status", "pc01"])

        assert result.exit_code == 0, result.output
        assert result.output.splitlines()[1].split(";")[7] == expected

    def test_explains_installations_that_did_not_run(self, runner, status_dir):
        (status_dir / "pc01_drivers.status").write_text(status_line() + "\n")
        (status_dir / "pc01_drivers-install.status").write_text(
            "202612021400 install: win11 format=1 token=aaa result=not-run rc=-\n"
        )

        result = runner.invoke(linbo_drivers.app, ["status"])

        assert "Windows = not-run: the installer did not finish before the next sync." in result.output

        state.format = state.csv = True
        assert "Windows = not-run" not in runner.invoke(linbo_drivers.app, ["status"]).output

    def test_works_with_tools_without_the_windows_result(self, runner, monkeypatch):
        # A linuxmuster-tools release before linbo_driverresult has no "windows".
        entry = {
            "hostname": "pc01", "image": "win11", "timestamp": "202612021430", "result": "staged",
            "profiles": ["hp-840"], "infCount": 3, "install": "task", "rc": 0, "current": True,
        }

        class OldManager:
            def __init__(self, school):
                pass

            def list(self):
                return [entry]

        monkeypatch.setattr(linbo_drivers, "LinboDriverStatusManager", OldManager)
        state.format = state.csv = True

        result = runner.invoke(linbo_drivers.app, ["status"])

        assert result.exit_code == 0, result.output
        assert result.output.splitlines()[1] == "pc01;win11;2026-12-02 14:30;staged;hp-840;3;task;-;0;yes"

    def test_one_host(self, runner, status_dir):
        (status_dir / "pc01_drivers.status").write_text(status_line() + "\n")
        (status_dir / "pc02_drivers.status").write_text(status_line() + "\n")
        state.format = state.csv = True

        result = runner.invoke(linbo_drivers.app, ["status", "pc02"])

        assert result.exit_code == 0, result.output
        assert [line.split(";")[0] for line in result.output.splitlines()] == ["Host", "pc02"]

    def test_explains_an_empty_table(self, runner, status_dir):
        result = runner.invoke(linbo_drivers.app, ["status"])
        assert result.exit_code == 0
        assert "No client has reported a driver status yet." in result.output

        result = runner.invoke(linbo_drivers.app, ["status", "pc03"])
        assert result.exit_code == 0
        assert "pc03 has not reported a driver status yet." in result.output

    def test_explains_entries_that_are_no_longer_current(self, runner, status_dir):
        (status_dir / "pc01_drivers.status").write_text(status_line() + "\n")
        (status_dir / "pc01_image.status").write_text('202612021500 applied: win11.qcow2 "202601010000"\n')

        result = runner.invoke(linbo_drivers.app, ["status"])

        assert result.exit_code == 0
        assert "Current = no: the client has synced the image again since" in result.output

    def test_no_hints_in_csv_or_raw_output(self, runner, status_dir):
        (status_dir / "pc01_drivers.status").write_text(status_line() + "\n")
        (status_dir / "pc01_image.status").write_text('202612021500 applied: win11.qcow2 "202601010000"\n')
        state.format = state.raw = True

        result = runner.invoke(linbo_drivers.app, ["status"])

        assert "Current = no" not in result.output
        assert len(result.output.splitlines()) == 2

    def test_unknown_host_fails(self, runner, status_dir):
        result = runner.invoke(linbo_drivers.app, ["status", "pc99"])

        assert result.exit_code == 1
        assert "pc99 is not a LINBO client of default-school." in result.output

    @pytest.mark.parametrize("args, message", [
        (["status", "../pc01"], "Invalid hostname: ../pc01"),
        (["status", "--school", "../etc"], "Invalid school name: ../etc"),
    ])
    def test_invalid_names_fail(self, runner, status_dir, args, message):
        result = runner.invoke(linbo_drivers.app, args)

        assert result.exit_code == 1
        assert message in result.output
