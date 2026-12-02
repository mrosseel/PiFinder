# VM test of nixos/pkgs/diagnostics.nix (ADR 0038):
# - A record has the event, the detail, the attachment and the journal. It
#   goes to /var/lib/pifinder/diagnostics, to PIFINDER-DIAG.TXT on a FAT
#   partition and to the data folder, there as the pifinder user.
# - Each place keeps the 5 newest records. A record is at most 1 MiB.
# - The script exits 0 when it cannot write, and with no FAT partition.
#
#   nix build -L .#checks.x86_64-linux.diagnostics
{ pkgs, ... }:
let
  diagnostics = import ../../pkgs/diagnostics.nix { inherit pkgs; };
in
{
  name = "diagnostics";

  nodes.machine = {
    environment.systemPackages = [ diagnostics pkgs.dosfstools ];
    users.users.pifinder = {
      isNormalUser = true;
      group = "users";
    };
  };

  testScript = ''
    DIR = "/var/lib/pifinder/diagnostics"
    DATA = "/home/pifinder/PiFinder_data/diagnostics"
    FAT = "/boot/firmware/PIFINDER-DIAG.TXT"

    machine.wait_for_unit("multi-user.target")
    machine.succeed(
        "truncate -s 64M /tmp/fw.img && mkfs.vfat -n FIRMWARE /tmp/fw.img"
        " && mkdir -p /boot/firmware && mount -o loop /tmp/fw.img /boot/firmware"
    )
    machine.succeed("echo 'Error: the test error' > /tmp/attach.txt")

    with subtest("a record goes to all three places"):
        machine.succeed("pifinder-diagnostics app-not-starting 'confirmed generation' /tmp/attach.txt")
        name = machine.succeed(f"ls {DIR}").strip()
        assert name.endswith("-app-not-starting.txt"), name
        record = machine.succeed(f"cat {DIR}/{name}")
        for part in [
            "Event:         app-not-starting",
            "Detail:        confirmed generation",
            "== Free space ==",
            "== pifinder.service ==",
            "== /tmp/attach.txt ==",
            "Error: the test error",
            "== Journal: this boot, last 300 lines ==",
        ]:
            assert part in record, part
        machine.succeed(f"cmp {DIR}/{name} {FAT}")
        machine.succeed(f"cmp {DIR}/{name} {DATA}/{name}")
        owner = machine.succeed(f"stat -c %U {DATA}/{name}").strip()
        assert owner == "pifinder", owner

    with subtest("each place keeps the 5 newest records"):
        for i in range(6):
            machine.succeed("sleep 1.1 && pifinder-diagnostics trial-rollback")
        for folder in (DIR, DATA):
            names = machine.succeed(f"ls {folder}").split()
            assert len(names) == 5, names
            assert all(n.endswith("-trial-rollback.txt") for n in names), names
        assert "trial-rollback" in machine.succeed(f"head -n 2 {FAT}")

    with subtest("a record is at most 1 MiB"):
        machine.succeed("head -c 3000000 /dev/zero | tr '\\0' x > /tmp/big.txt")
        machine.succeed("sleep 1.1 && pifinder-diagnostics update-failed failed /tmp/big.txt")
        size = int(machine.succeed(f"stat -c %s {DIR}/$(ls {DIR} | sort | tail -n 1)"))
        assert size == 1048576, size

    with subtest("the script never fails"):
        machine.succeed("umount /boot/firmware")
        machine.succeed("sleep 1.1 && pifinder-diagnostics space-freed")
        machine.succeed("PIFINDER_DIAG_DIR=/proc/no-such-dir pifinder-diagnostics update-failed")
  '';
}
