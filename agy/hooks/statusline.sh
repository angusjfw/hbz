#!/usr/bin/env bash
# Antigravity CLI statusLine.
# Layout: [vim] · [title] · cwd branch · ctx % [/window] · [cache % hit] ·
#         [↑in ↓out] · [$cost] · [quota] · model [effort] · [mode/agent/badges]
#
# Matches claude/hooks/statusline.sh and pi/extensions/footer.ts while surfacing
# the Antigravity-native JSON fields documented at antigravity.google/docs/cli/statusline.

set -u

input=$(cat)
jqr() { printf '%s' "$input" | jq -r "$1 // empty" 2>/dev/null; }

D=$'\033[2m'; B=$'\033[1m'
C=$'\033[36m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; M=$'\033[35m'
RST=$'\033[0m'
DIR=$D
NAME=$B
PREFIX=""
# local theme overlay, if one is installed (falls back to Claude's overlay)
if [ -f "$HOME/.gemini/antigravity-cli/statusline-colours.sh" ]; then
  . "$HOME/.gemini/antigravity-cli/statusline-colours.sh"
elif [ -f "$HOME/.claude/statusline-colours.sh" ]; then
  . "$HOME/.claude/statusline-colours.sh"
fi
SEP="${D} · ${RST}"

# usage level: bold → bold magenta → inverse magenta (matches claude & pi)
level() {
  if   (( $1 >= 90 )); then printf '%s' $'\033[1;7;35m'
  elif (( $1 >= 70 )); then printf '%s' $'\033[1;35m'
  else                      printf '%s' "$B"
  fi
}

fmt_tokens() {
  local n=${1%%.*}
  if   (( n >= 1000000 )); then awk -v n="$n" 'BEGIN { printf "%.1fM", n / 1000000 }'
  elif (( n >= 10000 ));   then awk -v n="$n" 'BEGIN { printf "%.0fk", n / 1000 }'
  elif (( n >= 1000 ));    then awk -v n="$n" 'BEGIN { printf "%.1fk", n / 1000 }'
  else                          printf '%d' "$n"
  fi
}

fmt_dur() {
  local s=${1%%.*}
  if   (( s >= 86400 )); then printf '%dd%dh' $(( s / 86400 )) $(( (s % 86400) / 3600 ))
  elif (( s >= 3600 ));  then printf '%dh%dm' $(( s / 3600 )) $(( (s % 3600) / 60 ))
  elif (( s >= 60 ));    then printf '%dm' $(( s / 60 ))
  else                        printf '%ds' "$s"
  fi
}

vim_mode=$(jqr '.vim.mode')
title=$(jqr '.conversation_title')
cwd=$(jqr '.workspace.current_dir')
[ -z "$cwd" ] && cwd=$(jqr '.cwd')
disp_cwd=${cwd/#$HOME/\~}

branch=""
if [ -n "$cwd" ]; then
  branch=$(git -C "$cwd" symbolic-ref --short HEAD 2>/dev/null \
        || git -C "$cwd" rev-parse --short HEAD 2>/dev/null)
fi

# context window & token stats
pct=$(jqr '.context_window.used_percentage')
pct=${pct%%.*}
win_size=$(jqr '.context_window.context_window_size')
in_tok=$(jqr '.context_window.total_input_tokens')
out_tok=$(jqr '.context_window.total_output_tokens')
cur_in=$(jqr '.context_window.current_usage.input_tokens')
cur_cr=$(jqr '.context_window.current_usage.cache_read_input_tokens')
cur_cw=$(jqr '.context_window.current_usage.cache_creation_input_tokens')

# estimated spend
cost_usd=$(jqr '.cost.total_usd')

# quota: map of bucket -> {remaining_fraction, reset_in_seconds, disabled}
# show the most constrained active bucket
quota_line=$(printf '%s' "$input" | jq -r '
  (.quota // {}) | to_entries
  | map(select((.value.disabled // false) | not) | select(.value.remaining_fraction != null))
  | sort_by(.value.remaining_fraction)
  | first // empty
  | "\((.value.remaining_fraction * 100) | floor)\t\(.value.reset_in_seconds // "")"
' 2>/dev/null)

# model & effort (skip appending effort if display_name already contains it)
model=$(jqr '.model.display_name // .model.id')
effort=$(jqr '.model.effort')

# runtime state
cycle_mode=$(jqr '.cycle_mode')
agent_name=$(jqr '.agent.name')
sandbox=$(jqr '.sandbox.enabled')
task_count=$(jqr '.task_count')
artifacts=$(jqr '.artifact_count')
pending=$(jqr '.pending_input_count')
running_subs=$(printf '%s' "$input" | jq -r '[(.subagents // [])[] | select(.status == "running")] | length' 2>/dev/null)

line="${PREFIX}"
if [ -n "$vim_mode" ]; then
  case "$vim_mode" in
    INSERT) line+="${G}${vim_mode}${RST}${SEP}" ;;
    VISUAL*) line+="${M}${vim_mode}${RST}${SEP}" ;;
    *) line+="${B}${vim_mode}${RST}${SEP}" ;;
  esac
fi

[ -n "$title" ] && line+="${NAME}${title}${RST}${SEP}"

line+="${DIR}${disp_cwd}"
[ -n "$branch" ] && line+=" ${branch}"
line+="${RST}"

# context usage
if [ -n "$pct" ]; then
  line+="${SEP}${D}ctx${RST} $(level "$pct")${pct}%${RST}"
  if [ -n "$win_size" ] && (( win_size > 0 )); then
    line+="${D}/$(fmt_tokens "$win_size")${RST}"
  fi
fi

# cache hit ratio from current_usage
if [ -n "$cur_cr" ] || [ -n "$cur_cw" ]; then
  ci=${cur_in:-0}; cr=${cur_cr:-0}; cw=${cur_cw:-0}
  total_prompt=$(( ci + cr + cw ))
  if (( total_prompt > 0 && (cr > 0 || cw > 0) )); then
    hit=$(( cr * 100 / total_prompt ))
    line+="${SEP}${D}cache ${hit}% hit${RST}"
  fi
fi

# cumulative session tokens
tok_seg=""
[ -n "$in_tok" ] && (( in_tok > 0 )) && tok_seg+="↑$(fmt_tokens "$in_tok")"
if [ -n "$out_tok" ] && (( out_tok > 0 )); then
  [ -n "$tok_seg" ] && tok_seg+=" "
  tok_seg+="↓$(fmt_tokens "$out_tok")"
fi
[ -n "$tok_seg" ] && line+="${SEP}${D}${tok_seg}${RST}"

# cost
if [ -n "$cost_usd" ] && awk -v c="$cost_usd" 'BEGIN { exit !(c > 0) }'; then
  line+="${SEP}${D}\$$(awk -v c="$cost_usd" 'BEGIN { printf "%.2f", c }')${RST}"
fi

# quota remaining & reset
if [ -n "$quota_line" ]; then
  IFS=$'\t' read -r qrem qsec <<< "$quota_line"
  if [ -n "$qrem" ]; then
    qused=$(( 100 - qrem ))
    qseg="${D}quota${RST} $(level "$qused")${qrem}%${RST}"
    if [ -n "$qsec" ] && (( ${qsec%%.*} > 0 )); then
      qseg+=" ${D}($(fmt_dur "$qsec"))${RST}"
    fi
    line+="${SEP}${qseg}"
  fi
fi

# model & effort
if [ -n "$model" ] || [ -n "$effort" ]; then
  line+="${SEP}"
  [ -n "$model" ] && line+="${B}${C}${model}${RST}"
  if [ -n "$effort" ]; then
    model_lc=${model,,}
    effort_lc=${effort,,}
    if [[ "$model_lc" != *"($effort_lc)"* ]]; then
      [ -n "$model" ] && line+=" "
      line+="${C}${effort}${RST}"
    fi
  fi
fi

# runtime badges (only when active/non-zero)
badges=()
[ -n "$cycle_mode" ] && badges+=("${Y}${cycle_mode}${RST}")
[ -n "$agent_name" ] && badges+=("${D}@${agent_name}${RST}")
[ "$sandbox" = "true" ] && badges+=("${D}sandbox${RST}")
[ -n "$running_subs" ] && (( running_subs > 0 )) && badges+=("${M}${running_subs} sub${RST}")
[ -n "$task_count" ] && (( task_count > 0 )) && badges+=("${Y}${task_count} bg${RST}")
[ -n "$artifacts" ] && (( artifacts > 0 )) && badges+=("${D}${artifacts} art${RST}")
[ -n "$pending" ] && (( pending > 0 )) && badges+=("${D}${pending} queued${RST}")
if (( ${#badges[@]} > 0 )); then
  line+="${SEP}$(IFS=' '; echo "${badges[*]}")"
fi

printf '%s' "$line"
