# VM test of the data packs on the device (ADR 0040, nixos/packs.nix and
# python/PiFinder/pack_service.py):
# - The pack list names the pack, but the pack is not in the store.
# - "Get" from the pifinder user downloads the pack from a binary cache and
#   sets its profile. The files are readable through the profile.
# - A system with a new pack version updates the pack. The old version stays
#   while a kept system generation lists it.
# - "Off" removes the profile and deletes the pack and its shards.
# - Without the cache, "Get" fails with the error "offline".
#
# The node "cache" serves two versions of a small test pack with nix-serve.
# No step needs the internet.
#
#   nix build -L .#checks.x86_64-linux.packs
{ pkgs, lib, ... }:
let
  # A test key. It signs only the test cache.
  publicKey = "packs-test-1:RP0lQSod/e8Jbpc/7Vbj+KWRNdidlOvR4ka18Ro/fAU=";
  secretKey = pkgs.writeText "packs-test.sec"
    "packs-test-1:fx5X35umxRpWEB0eiuwt4OflL/v/Os4oSIFuBRtp0ZJE/SVBKh397wlulz/tVuP4pZE12J2U69HiRrXxGj98BQ==";

  # A fixed-output shard with one file, like nixos/pkgs/data-pack.nix. The
  # NAR hash and size come from `nix hash path` and `nix-store --dump`.
  shard = name: file: content: narHash: pkgs.runCommand name {
    outputHashMode = "recursive";
    outputHashAlgo = "sha256";
    outputHash = narHash;
    passthru = { inherit narHash; narSize = 464; };
  } ''
    mkdir -p $out/0
    printf '%s' '${content}' > $out/0/${file}
  '';

  shardA1 = shard "test-pack-0-0" "a_POSS.jpg" "a1" "sha256-AvjWepCBBRugvfrXKiN5U9tNxWzNpTm0sE8H09UhpVY=";
  shardA2 = shard "test-pack-0-0" "a_POSS.jpg" "a2" "sha256-xcqHGHebmoG8UsgmBXWr0jrDAJDqPX5J79vjp5ieNQY=";
  shardB = shard "test-pack-0-1" "b_POSS.jpg" "b1" "sha256-sUwLYeOBKVNhF/9IGaUbUVsxdi7nRZ6JVEg0A08aO10=";

  mkPack = version: shards: pkgs.symlinkJoin {
    name = "pifinder-test-pack-${version}";
    paths = builtins.attrValues shards;
    passthru = {
      inherit shards;
      shardInfo = lib.mapAttrs (_: s: { inherit (s) narHash narSize; }) shards;
      formatVersion = 1;
      bytes = 4;
      narSize = 928;
    };
  };
  packV1 = mkPack "v1" { test-pack-0-0 = shardA1; test-pack-0-1 = shardB; };
  packV2 = mkPack "v2" { test-pack-0-0 = shardA2; test-pack-0-1 = shardB; };

  # The modules of the pack service, without the rest of the app.
  pythonSrc = lib.fileset.toSource {
    root = ../../../python;
    fileset = lib.fileset.unions (map (f: ../../../python/PiFinder + "/${f}") [
      "__init__.py" "data_packs.py" "delta_updates.py" "diagnostics.py"
      "generations.py" "nixos_upgrade.py" "pack_service.py"
    ]);
  };
  # data_packs.request_selection as the app calls it.
  packRequest = pkgs.writeShellScriptBin "pack-request" ''
    cd ${pythonSrc}
    exec ${pkgs.python3}/bin/python3 -c '
    import sys
    from PiFinder import data_packs
    sys.exit(0 if data_packs.request_selection(sys.argv[1], sys.argv[2] == "on") else 1)
    ' "$@"
  '';
  storePath = drv: builtins.unsafeDiscardStringContext "${drv}";
in
{
  name = "packs";

  nodes.cache = {
    services.nix-serve = {
      enable = true;
      secretKeyFile = "${secretKey}";
      openFirewall = true;
    };
    # Both versions in the store of the cache.
    system.extraDependencies = [ packV1 packV2 ];
  };

  nodes.pi = { config, ... }: {
    imports = [ ../../packs.nix ];
    options.pifinder.deltaUrl = lib.mkOption { default = ""; };
    config = {
      _module.args.pifinderPythonEnv = pkgs.python3;
      pifinder.packs.test-pack.package = packV1;
      specialisation.v2.configuration.pifinder.packs.test-pack.package = lib.mkForce packV2;
      systemd.services.pifinder-packs.serviceConfig.WorkingDirectory = lib.mkForce "${pythonSrc}";
      # The test starts the service itself.
      systemd.timers.pifinder-packs.enable = false;
      nix.settings = {
        substituters = lib.mkForce [ "http://cache:5000" ];
        trusted-public-keys = lib.mkForce [ publicKey ];
        experimental-features = [ "nix-command" ];
        connect-timeout = 3;
        download-attempts = 1;
      };
      # A store with only the closure of this system. The store of the host
      # would show the test packs as files.
      virtualisation.mountHostNixStore = false;
      virtualisation.useNixStoreImage = true;
      virtualisation.writableStore = true;
      # The service keeps 512 MiB free; a tmpfs upper layer is too small.
      virtualisation.writableStoreUseTmpfs = false;
      environment.systemPackages = [ packRequest ];
      users.users.pifinder = {
        isNormalUser = true;
        group = "users";
      };
      systemd.tmpfiles.rules = [ "d /run/pifinder 0755 pifinder users -" ];
      virtualisation.diskSize = 2048;
    };
  };

  testScript = ''
    import json

    V1 = "${storePath packV1}"
    V2 = "${storePath packV2}"
    A1 = "${storePath shardA1}"
    A2 = "${storePath shardA2}"
    B = "${storePath shardB}"
    PROFILE = "/nix/var/nix/profiles/packs/test-pack"

    def status():
        raw = pi.succeed("cat /run/pifinder/packs-status.json")
        return json.loads(raw)["test-pack"]

    def request(on):
        pi.succeed(f"su pifinder -c 'pack-request test-pack {on}'")

    def valid(path):
        return pi.execute(f"nix-store --check-validity {path}")[0] == 0

    def wait_state(state):
        try:
            pi.wait_until_succeeds(
                "test \"$(${pkgs.jq}/bin/jq -r '.\"test-pack\".state' "
                f"/run/pifinder/packs-status.json)\" = {state}",
                timeout=60,
            )
        except Exception:
            print(pi.execute("cat /run/pifinder/packs-status.json")[1])
            print(pi.execute("journalctl -u pifinder-packs --no-pager")[1])
            print(pi.execute("cat /run/pifinder/packs-nix.log")[1])
            raise

    start_all()
    cache.wait_for_unit("nix-serve.service")
    cache.wait_for_open_port(5000)
    pi.wait_for_unit("multi-user.target")

    with subtest("the list names the pack, which is not in the store"):
        listed = json.loads(pi.succeed("cat /etc/pifinder/packs.json"))["packs"][0]
        assert listed["storePath"] == V1, listed
        assert [s["name"] for s in listed["shards"]] == ["test-pack-0-0", "test-pack-0-1"]
        assert not valid(V1)
        pi.succeed("systemctl start pifinder-packs.service")
        assert status()["state"] == "off", status()

    with subtest("Get downloads the pack and sets its profile"):
        request("on")
        wait_state("installed")
        assert pi.succeed(f"readlink -f {PROFILE}").strip() == V1
        assert pi.succeed(f"cat {PROFILE}/0/a_POSS.jpg") == "a1"
        assert pi.succeed(f"cat {PROFILE}/0/b_POSS.jpg") == "b1"
        selection = json.loads(pi.succeed("cat /var/lib/pifinder/pack-selection.json"))
        assert selection == {"test-pack": True}, selection
        pi.fail("test -e /run/pifinder/pack-selection-request.json")

    with subtest("a system with a new pack version updates the pack"):
        # A test VM has no system profile. On a PiFinder, the generation of
        # the system before the update is kept.
        pi.succeed("nix-env -p /nix/var/nix/profiles/system --set $(readlink -f /run/booted-system)")
        pi.succeed("/run/current-system/specialisation/v2/bin/switch-to-configuration test")
        pi.succeed("systemctl start pifinder-packs.service")
        wait_state("installed")
        assert pi.succeed(f"readlink -f {PROFILE}").strip() == V2
        assert pi.succeed(f"cat {PROFILE}/0/a_POSS.jpg") == "a2"
        # The kept system generation lists v1, so a rollback finds it.
        assert valid(V1)
        gens = pi.succeed("ls /nix/var/nix/profiles/packs").split()
        assert "test-pack-1-link" in gens, gens

    with subtest("Off removes the profile and deletes the pack and its shards"):
        request("off")
        wait_state("off")
        pi.fail(f"test -e {PROFILE}")
        pi.succeed("test -z \"$(ls /nix/var/nix/profiles/packs)\"")
        for path in [V1, V2, A1, A2, B]:
            assert not valid(path), path
            pi.fail(f"test -e {path}")

    with subtest("without the cache, Get fails with the error offline"):
        cache.shutdown()
        request("on")
        wait_state("failed")
        assert status()["error"] == "offline", status()
        pi.fail(f"test -e {PROFILE}")
  '';
}
