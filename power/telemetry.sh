#!/bin/sh
# Read the first present system battery directly; optional root is for fixtures.
set -eu
mode=${1:-all}
root=${2:-/sys/class/power_supply}
[ "$mode" = all ] || [ "$mode" = dynamic ] || exit 2
for battery in "$root"/*; do
  [ -d "$battery" ] || continue
  [ -r "$battery/type" ] || continue
  type=''; IFS= read -r type < "$battery/type" 2>/dev/null || continue
  [ "$type" = Battery ] || continue
  if [ -r "$battery/scope" ]; then
    scope=''; IFS= read -r scope < "$battery/scope" || true
    [ "$scope" != Device ] || continue
  fi
  if [ -r "$battery/present" ]; then
    present=''; IFS= read -r present < "$battery/present" || true
    [ "$present" != 0 ] || continue
  fi
  printf 'device\t%s\n' "${battery##*/}"
  fields='status capacity voltage_now current_now power_now charge_now energy_now charge_control_start_threshold charge_control_end_threshold'
  if [ "$mode" = all ]; then
    fields="$fields voltage_min_design charge_full_design charge_full energy_full_design energy_full cycle_count"
  fi
  for key in $fields; do
    [ -r "$battery/$key" ] || continue
    value=''; IFS= read -r value < "$battery/$key" 2>/dev/null || continue
    [ -n "$value" ] && printf '%s\t%s\n' "$key" "$value"
  done
  exit 0
done
