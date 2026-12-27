# The plugins in daily use, in the order ~/.zshrc loads them, with nothing of the
# user's own: no history, aliases or credentials.
export KEYTIMEOUT=1
fpath+=("$PURE_FPATH")
autoload -U promptinit && promptinit
prompt pure

autoload -U compinit && compinit -C -d "$COMPDUMP"
zstyle ':completion:*' menu select matcher-list 'm:{a-zA-Z}={A-Za-z}'

HISTFILE=$HOME/.zsh_history
HISTSIZE=SAVEHIST=100000
setopt sharehistory extendedhistory HIST_IGNORE_SPACE HIST_IGNORE_ALL_DUPS

source "$SUBSTRING_SEARCH"
zmodload zsh/terminfo
bindkey '^[[A' history-substring-search-up
bindkey '^[[B' history-substring-search-down
bindkey -M viins '^[[A' history-substring-search-up
bindkey -M viins '^[[B' history-substring-search-down
bindkey "$terminfo[kcuu1]" history-substring-search-up
bindkey "$terminfo[kcud1]" history-substring-search-down
bindkey -M vicmd 'k' history-substring-search-up
bindkey -M vicmd 'j' history-substring-search-down

source <(fzf --zsh)

if [[ -n $ZVM ]]; then
  source "$ZVM"
fi

(( $+commands[direnv] )) && eval "$(direnv hook zsh)"

[[ -n $ZCC_BIN ]] && eval "$($ZCC_BIN init zsh)"
if [[ -n $FAKE_ZCC ]]; then
  _zcc_bin=$FAKE_ZCC
  export FAKE_LINES=$_zcc_lines
fi

# For the tests: Ctrl-X Ctrl-K writes out every binding, leaving the line alone.
_dump_keys() {
  zmodload zsh/complist
  local map
  for map in viins vicmd emacs visual menuselect; do
    bindkey -M $map -L
  done > $HOME/keys.tmp
  mv $HOME/keys.tmp $HOME/keys
}
_bind_dump() {
  bindkey -M emacs '^X^K' _dump_keys
  bindkey -M viins '^X^K' _dump_keys
  bindkey -M vicmd '^X^K' _dump_keys
}
zle -N _dump_keys
if [[ -n $ZVM ]]; then
  zvm_after_init_commands+=(_bind_dump)
else
  _bind_dump
fi
