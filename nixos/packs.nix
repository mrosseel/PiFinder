# Data packs on the device (ADR 0040).
#
# The pack list: /etc/pifinder/packs.json names the pack versions that this
# system was built with. The store paths are written without their string
# context, so the packs and their shards stay outside the system closure.
{ config, lib, ... }:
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

  config = {
    environment.etc."pifinder/packs.json".text = builtins.toJSON packList;
  };
}
