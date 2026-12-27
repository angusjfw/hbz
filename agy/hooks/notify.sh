#!/usr/bin/env bash
# Antigravity CLI Stop hook — tmux display-message + macOS notification.
# Skips when the user is already focused on the triggering pane, or when the
# turn was cancelled by the user. Always prints `{}` on stdout for Antigravity.

input=$(cat)
printf '{}\n'

jq_str() {
  command -v jq >/dev/null 2>&1 || return 0
  printf '%s' "$input" | jq -r "$1 // empty" 2>/dev/null
}

reason=$(jq_str '.terminationReason')
[ "$reason" = "USER_CANCELED" ] && exit 0

cwd=$(jq_str '.cwd')
[ -z "$cwd" ] && cwd="$PWD"

err=$(jq_str '.error')
last_prompt=$(jq_str '.lastUserInput' | tr '\n\r\t' '   ' | sed 's/  */ /g; s/^ //; s/ $//')
if [ -n "$err" ]; then
  body="error: ${err}"
elif [ -n "$last_prompt" ]; then
  if [ "${#last_prompt}" -gt 72 ]; then
    body="done (${last_prompt:0:71}…)"
  else
    body="done (${last_prompt})"
  fi
else
  body="ready"
fi

branch=$(git -C "$cwd" branch --show-current 2>/dev/null)
title="${branch:+[$branch] }Antigravity"

mac_notify() {
  [ "$(uname)" = Darwin ] || return 0
  local safe_body=${body//\\/\\\\}
  safe_body=${safe_body//\"/\\\"}
  local safe_title=${title//\\/\\\\}
  safe_title=${safe_title//\"/\\\"}
  osascript -e "display notification \"$safe_body\" with title \"$safe_title\" sound name \"Ping\"" 2>/dev/null &
}

if [ -n "${TMUX:-}" ] && [ -n "${TMUX_PANE:-}" ]; then
  IFS=$'\t' read -r pane_active win_active attached where < <(
    tmux display-message -t "$TMUX_PANE" -p '#{pane_active}	#{window_active}	#{session_attached}	#{window_index}:#{window_name}' 2>/dev/null
  )
  if [ "$pane_active" = "1" ] && [ "$win_active" = "1" ] && [ "${attached:-0}" != "0" ]; then
    # Same pane — on macOS, still notify if the terminal isn't frontmost
    if [ "$(uname)" = Darwin ]; then
      frontmost=$(osascript -e 'tell application "System Events" to get name of first application process whose frontmost is true' 2>/dev/null)
      [ "$frontmost" != "ghostty" ] && mac_notify
    fi
  else
    mac_notify
    if [ -n "${where:-}" ]; then
      # '#' would be interpreted as a tmux format sequence
      tmux display-message "[$where] agy: ${body//#/##}" 2>/dev/null
    fi
  fi
else
  mac_notify
fi
