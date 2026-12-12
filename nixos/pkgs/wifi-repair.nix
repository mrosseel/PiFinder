{ pkgs }:
# Completes the WiFi networks of a device that came from Pi OS (ADR 0039).
#
# The Pi OS migration converts wpa_supplicant.conf to NetworkManager
# keyfiles with the SSID and the password only, and the 2.6.4 converter
# can get the password wrong: it cuts a password at the first '#' (as if it
# were a comment), and it escapes ';' and '\' in a way that NetworkManager
# does not read back. So this script sets each password again from
# wpa_supplicant.conf. Pi OS also used:
# - the WiFi country (country= in wpa_supplicant.conf, else country_code=
#   in hostapd.conf). Without it the WiFi chip keeps its default region,
#   which can leave out the channel of the network (for example 2.4 GHz
#   channel 12 or 13 in Europe), and the network is not visible.
# - scan_ssid=1 for a hidden network. NetworkManager finds a hidden network
#   only with 802-11-wireless.hidden.
# - key_mgmt=SAE for a WPA3-only network. The keyfile has wpa-psk.
# - no protected management frames (the wpa_supplicant default). The
#   NetworkManager default is "optional", which some routers refuse.
# - priority=, which becomes connection.autoconnect-priority.
#
# The old ext4 file system is still on the card as /ext2_saved/image until
# the cleanup deletes it, so this script reads the Pi OS files from there.
# It writes the country to /var/lib/pifinder/wifi-country, which the
# pifinder-wifi-country service applies at each boot.
pkgs.writeShellApplication {
  name = "pifinder-wifi-repair";
  runtimeInputs = with pkgs; [ coreutils gawk gnugrep gnused util-linux networkmanager iw ];
  text = ''
    image=/ext2_saved/image
    state=/var/lib/pifinder
    mnt=$(mktemp -d)
    log() { echo "wifi-repair: $*"; }

    mount -t ext4 -o ro,loop,noload "$image" "$mnt" || {
      log "cannot mount $image"
      exit 0
    }
    trap 'umount "$mnt" 2>/dev/null; rmdir "$mnt"' EXIT

    wpa="$mnt/etc/wpa_supplicant/wpa_supplicant.conf"
    hostapd="$mnt/etc/hostapd/hostapd.conf"

    country=""
    if [ -f "$wpa" ]; then
      country=$(sed -n 's/^[[:space:]]*country=\([A-Za-z][A-Za-z]\).*/\1/p' "$wpa" | head -n 1)
    fi
    if [ -z "$country" ] && [ -f "$hostapd" ]; then
      country=$(sed -n 's/^[[:space:]]*country_code=\([A-Za-z][A-Za-z]\).*/\1/p' "$hostapd" | head -n 1)
    fi
    if [ -n "$country" ]; then
      country=$(printf '%s' "$country" | tr '[:lower:]' '[:upper:]')
      mkdir -p "$state"
      printf '%s\n' "$country" > "$state/wifi-country"
      iw reg set "$country" || log "iw reg set $country failed"
      log "WiFi country $country"
    fi

    [ -f "$wpa" ] || exit 0

    # One line per network: ssid, scan_ssid, key_mgmt, priority, psk,
    # separated by the unit separator (0x1f), which no name or password has.
    # A quoted ssid is the name; an unquoted one is hex. A comment is a line
    # that starts with '#': a '#' in a quoted value is part of the value.
    networks=$(awk '
      function clean(v) { sub(/^[ \t]+/, "", v); sub(/[ \t\r]+$/, "", v); return v }
      /^[ \t]*#/ { next }
      /^[ \t]*network[ \t]*=[ \t]*\{/ { inside = 1; ssid = ""; scan = 0; km = ""; prio = ""; psk = ""; next }
      inside && /^[ \t]*\}[ \t\r]*$/ {
        if (ssid != "") printf "%s\037%s\037%s\037%s\037%s\n", ssid, scan, km, prio, psk
        inside = 0; next
      }
      inside {
        line = $0
        eq = index(line, "="); if (eq == 0) next
        key = clean(substr(line, 1, eq - 1)); val = clean(substr(line, eq + 1))
        if (key == "ssid") ssid = val
        else if (key == "scan_ssid") scan = val
        else if (key == "key_mgmt") km = val
        else if (key == "priority") prio = val
        else if (key == "psk") psk = val
        else if (key == "sae_password" && psk == "") psk = val
      }
    ' "$wpa")

    # NetworkManager must be up to change its connections.
    for _ in $(seq 1 30); do
      nmcli -t general status >/dev/null 2>&1 && break
      sleep 1
    done

    # A quoted psk is the passphrase; an unquoted one is the 64-hex key,
    # which NetworkManager also accepts.
    unquote() {
      case "$1" in
        \"*\") v=''${1#\"}; printf '%s' "''${v%\"}" ;;
        *) printf '%s' "$1" ;;
      esac
    }

    decode_ssid() {
      case "$1" in
        \"*\") v=''${1#\"}; printf '%s' "''${v%\"}" ;;
        *) printf '%b' "$(printf '%s' "$1" | sed 's/../\\x&/g')" ;;
      esac
    }

    # The WiFi client connections and their SSIDs. nmcli -g escapes ':'
    # and '\' with a backslash.
    while IFS=: read -r uuid type; do
      [ "$type" = 802-11-wireless ] || continue
      mode=$(nmcli -g 802-11-wireless.mode connection show "$uuid")
      [ "$mode" = ap ] && continue
      ssid=$(nmcli -g 802-11-wireless.ssid connection show "$uuid" | sed 's/\\\(.\)/\1/g')
      keymgmt=$(nmcli -g 802-11-wireless-security.key-mgmt connection show "$uuid")

      args=(connection.interface-name "")
      while IFS=$'\x1f' read -r wssid scan km prio wpsk; do
        [ -n "$wssid" ] || continue
        [ "$(decode_ssid "$wssid")" = "$ssid" ] || continue
        if [ "$scan" = 1 ]; then
          args+=(802-11-wireless.hidden yes)
        fi
        if [ -n "$prio" ] && [ "$prio" -eq "$prio" ] 2>/dev/null; then
          args+=(connection.autoconnect-priority "$prio")
        fi
        if [ "$keymgmt" = wpa-psk ] && [ -n "$wpsk" ]; then
          args+=(802-11-wireless-security.psk "$(unquote "$wpsk")")
        fi
        if [ "$keymgmt" = wpa-psk ]; then
          case " $km " in
            *" SAE "*)
              case " $km " in
                *" WPA-PSK "*) args+=(802-11-wireless-security.pmf disable) ;;
                *) args+=(802-11-wireless-security.key-mgmt sae) ;;
              esac
              ;;
            *) args+=(802-11-wireless-security.pmf disable) ;;
          esac
        fi
      done <<< "$networks"

      if nmcli connection modify "$uuid" "''${args[@]}"; then
        log "updated $ssid"
      else
        log "could not update $ssid"
      fi
    done < <(nmcli -t -f UUID,TYPE connection show)
  '';
}
