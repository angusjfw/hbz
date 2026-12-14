#!/usr/bin/env bash
# Claude Code statusLine.
# Layout: [name] · cwd branch · ctx % · [cache] · [spend] · model effort · [style]
#
# Effort comes from the statusLine JSON (.effort.level); fallbacks for
# older versions: CLAUDE_CODE_EFFORT_LEVEL env → effortLevel in
# ~/.claude/settings.json → model default.

set -u

input=$(cat)
jqr() { printf '%s' "$input" | jq -r "$1 // empty" 2>/dev/null; }

cwd=$(jqr '.workspace.current_dir')
[ -z "$cwd" ] && cwd=$(jqr '.cwd')
model=$(jqr '.model.display_name')
model_id=$(jqr '.model.id')
pct=$(jqr '.context_window.used_percentage')
pct=${pct%%.*}
pct=${pct:-0}
style=$(jqr '.output_style.name')
name=$(jqr '.session_name')   # set by --name or /rename

D=$'\033[2m'; B=$'\033[1m'
C=$'\033[36m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; M=$'\033[35m'
RST=$'\033[0m'
DIR=$D      # cwd colour
NAME=$B     # session name colour
PREFIX=""   # drawn before the cwd
# local theme overlay, if one is installed: may override any of the above
[ -f "$HOME/.claude/statusline-colours.sh" ] && . "$HOME/.claude/statusline-colours.sh"
SEP="${D} · ${RST}"

disp_cwd=${cwd/#$HOME/\~}

branch=$(git -C "$cwd" symbolic-ref --short HEAD 2>/dev/null \
      || git -C "$cwd" rev-parse --short HEAD 2>/dev/null)

# usage level: bold → bold magenta → inverse magenta. Traffic-light
# colours are kept for the cache segment alone.
level() {
  if   (( $1 >= 90 )); then printf '%s' $'\033[1;7;35m'
  elif (( $1 >= 70 )); then printf '%s' $'\033[1;35m'
  else                      printf '%s' "$B"
  fi
}

effort=$(jqr '.effort.level')
[ -z "$effort" ] && effort="${CLAUDE_CODE_EFFORT_LEVEL:-}"
if [ -z "$effort" ] || [ "$effort" = "auto" ]; then
  effort=$(jq -r '.effortLevel // empty' "$HOME/.claude/settings.json" 2>/dev/null)
fi
if [ -z "$effort" ]; then
  case "$model_id" in
    *opus-4-7*)              effort="xhigh" ;;
    *opus-4-6*|*sonnet-4-6*) effort="high"  ;;
  esac
fi

line="${PREFIX}"
[ -n "$name" ] && line+="${NAME}${name}${RST}${SEP}"
line+="${DIR}${disp_cwd}"
[ -n "$branch" ] && line+=" ${branch}"
line+="${RST}"

line+="${SEP}${D}ctx${RST} $(level "$pct")${pct}%${RST}"

# prompt cache: green while warm, yellow in its last 5 minutes, red once cold
if [ "$(jqr '.prompt_cache.caching_observed')" = "true" ]; then
  expires=$(jqr '.prompt_cache.expires_at')
  hit=$(jqr '.prompt_cache.hit_ratio')
  if [ "$(jqr '.prompt_cache.warm')" = "true" ] && [ -n "$expires" ]; then
    left=$(( (${expires%%.*} - $(date +%s)) / 60 ))
    if   (( left >= 5 )); then cache="${G}cache ${left}m${RST}"
    elif (( left >= 1 )); then cache="${Y}cache ${left}m${RST}"
    else                       cache="${Y}cache <1m${RST}"
    fi
  else
    cache="${R}cache cold${RST}"
  fi
  [ -n "$hit" ] && cache+=" ${D}$(printf '%.0f' "$(echo "$hit * 100" | bc -l)")% hit${RST}"
  line+="${SEP}${cache}"
fi

# spend, in grey: list-price session estimate and the subscription 5h window
spend=""
cost=$(jqr '.cost.total_cost_usd')
if [ -n "$cost" ] && [ "$(echo "$cost > 0" | bc -l)" = 1 ]; then
  spend+="${D}\$$(printf '%.2f' "$cost")${RST}"
fi
five=$(jqr '.rate_limits.five_hour.used_percentage')
if [ -n "$five" ]; then
  five=${five%%.*}
  [ -n "$spend" ] && spend+=" "
  if (( five >= 70 )); then spend+="${D}5h${RST} $(level "$five")${five}%${RST}"
  else                      spend+="${D}5h ${five}%${RST}"
  fi
fi
[ -n "$spend" ] && line+="${SEP}${spend}"

if [ -n "$model" ] || [ -n "$effort" ]; then
  line+="${SEP}"
  [ -n "$model" ] && line+="${B}${C}${model}${RST}"
  [ -n "$model" ] && [ -n "$effort" ] && line+=" "
  [ -n "$effort" ] && line+="${C}${effort}${RST}"
fi

if [ -n "$style" ] && [ "$style" != "default" ]; then
  line+="${SEP}${D}${style}${RST}"
fi

printf '%s' "$line"
