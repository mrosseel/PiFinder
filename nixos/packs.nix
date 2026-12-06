# Data packs on the device (ADR 0040).
#
# The pack list: /etc/pifinder/packs.json names the pack versions that this
# system was built with. The store paths are written without their string
# context, so the packs and their shards stay outside the system closure.
#
# pifinder-packs (python/PiFinder/pack_service.py) makes the profiles in
# /nix/var/nix/profiles/packs match the list and the selection. Its timer
# starts it after boot and each hour, so a failed download tries again. The
# app starts it when the user downloads or deletes a pack.
#
# The pack cache: CI uploads the packs and their shards to a public S3
# bucket, a plain binary cache signed with its own key. The device downloads
# the packs from there, so no pack data goes through cache.pifinder.io. The
# differ reads the same bucket to patch a changed shard.
{ config, lib, pkgs, pifinderPythonEnv, ... }:
let
  cfg = config.pifinder;
  storePath = drv: builtins.unsafeDiscardStringContext "${drv}";
  packEntry = name: pack: {
    inherit name;
    inherit (pack) inFullImage;
    inherit (pack.package) formatVersion bytes narSize;
    storePath = storePath pack.package;
    shards = lib.mapAttrsToList (shardName: shard: {
      name = shardName;
      storePath = storePath shard;
      inherit (pack.package.shardInfo.${shardName}) narHash narSize;
    }) pack.package.shards;
  };
  packList = { packs = lib.mapAttrsToList packEntry cfg.packs; };
  packCacheOn = cfg.packCache.publicKey != "";
  serviceEnv =
    lib.optional (cfg.deltaUrl != "") "PIFINDER_DELTA_URL=${cfg.deltaUrl}"
    ++ lib.optional packCacheOn "PIFINDER_PACK_CACHE=${cfg.packCache.url}";
in {
  options.pifinder.packs = lib.mkOption {
    type = lib.types.attrsOf (lib.types.submodule {
      options = {
        package = lib.mkOption {
          type = lib.types.package;
          description = "The pack, from nixos/pkgs/data-pack.nix.";
        };
        inFullImage = lib.mkOption {
          type = lib.types.bool;
          default = false;
          description = "The full SD image has this pack installed.";
        };
      };
    });
    default = { };
    description = "The data packs that go with this system.";
  };

  options.pifinder.packCache = {
    url = lib.mkOption {
      type = lib.types.str;
      # The same bucket as .github/scripts/push_packs.sh.
      default = "https://pifinder-packs.s3.us-west-1.amazonaws.com";
      description = "The plain binary cache with the data packs.";
    };
    publicKey = lib.mkOption {
      type = lib.types.str;
      default = "";
      description = ''
        The key that signs the pack cache, "pifinder-packs-1:<base64>".
        Empty: the device does not use the pack cache. Never set a
        placeholder: an invalid key stops every nix command.
      '';
    };
  };

  config = {
    environment.etc."pifinder/packs.json".text = builtins.toJSON packList;

    # Last in the order: only a pack path is in this cache, so a system
    # update asks it only for paths that the other caches do not have.
    nix.settings = lib.mkIf packCacheOn {
      substituters = [ "${cfg.packCache.url}?priority=60" ];
      trusted-public-keys = [ cfg.packCache.publicKey ];
    };

    systemd.services.pifinder-packs = {
      description = "PiFinder data packs";
      after = [ "network-online.target" "nix-daemon.socket" ];
      wants = [ "network-online.target" ];
      # Recovery mode (ADR 0038) changes nothing on the card.
      unitConfig.ConditionPathExists = "!/run/pifinder-recovery-mode";
      serviceConfig = {
        Type = "oneshot";
        WorkingDirectory = "/home/pifinder/PiFinder/python";
        ExecStart = "${pifinderPythonEnv}/bin/python -m PiFinder.pack_service";
      } // lib.optionalAttrs (serviceEnv != [ ]) {
        Environment = serviceEnv;
      };
      # zstd applies the delta patches. The adoption on a migrated card
      # runs in sh, with unshare and mount from util-linux.
      path = with pkgs; [ nix coreutils zstd util-linux bash ];
    };

    systemd.timers.pifinder-packs = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "1min";
        OnUnitInactiveSec = "1h";
      };
    };

    # The app restarts the service after it writes a new selection. The
    # restart also stops a download, so "Delete" takes effect at once.
    security.sudo.extraRules = [{
      users = [ "pifinder" ];
      commands = [{
        command = "/run/current-system/sw/bin/systemctl restart --no-block pifinder-packs.service";
        options = [ "NOPASSWD" ];
      }];
    }];
  };
}
