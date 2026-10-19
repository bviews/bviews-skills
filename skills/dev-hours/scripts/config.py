#!/usr/bin/env python3
"""Configuration for dev-hours.

Nothing about a particular person, employer or repository is baked into the
code. Everything that differs between users lives in a JSON config file, looked
up in this order (first hit wins):

    1. --config <path>
    2. $DEV_HOURS_CONFIG
    3. ./.dev-hours.json          (per project / per client)
    4. <data-dir>/config.json     (default: ~/.dev-hours/config.json)

Any key may also be overridden on the command line. See config.example.json.
"""
import json
import os

DEFAULTS = {
    # Output language. Precedence: --lang > this config > 'zh'.
    # When invoked through the skill and nothing is pinned here, Claude passes
    # --lang for the language of the conversation. 'auto' reads the shell locale
    # instead: zh when it looks Chinese, otherwise en.
    'lang': 'zh',
    # Hours east of UTC used to split the data into days. 8 = China Standard Time.
    'timezone': 8,
    # Shown on the report and used for the invoice sheet.
    'currency': 'USD',
    # Leave null to derive the symbol from the currency code above.
    'currency_symbol': None,
    # Hourly rate for the Excel invoice sheet; 0 leaves the cell empty.
    'rate': 0,
    'client': '',
    # Overrides the auto-generated report title ('{scope}' is substituted).
    'report_title': '',
    # A session directory is not a project: a workspace that merely holds
    # several repositories is often worked on from its root. When this is on,
    # the repositories a session actually worked in are read out of the
    # transcript and the hours are filed under them; a directory that belongs
    # to no repository stays under the workspace root. 'markers' is what makes
    # a directory a repository.
    'projects': {
        'detect_subprojects': True,
        'markers': ['.git'],
        # A session of this workspace that works in a repository outside it is
        # working on something else; that time is dropped rather than banked
        # under the workspace root. Only repositories count as "outside" --
        # scratch files and temp directories say nothing about whose work it is.
        'drop_outside_work': True,
    },
    # Which GitHub repo an issue/PR number in a transcript belongs to. Used by
    # the skill when it turns "#123" into a human-readable delivery note.
    'issue_repos': {
        'default_owner': '',
        'map': {},
    },
    # Counting thresholds, all in seconds except typing_speed (seconds/char).
    'thresholds': {
        'agent_gap_max': 10 * 60,
        'user_gap_max': 15 * 60,
        'user_away_credit': 3 * 60,
        'typing_speed': 0.75,
        'typing_min': 30,
        'typing_max': 8 * 60,
        'slot_merge_gap': 15 * 60,
    },
}

CONFIG_ENV = 'DEV_HOURS_CONFIG'
PROJECT_CONFIG = '.dev-hours.json'

# Only used when the config does not spell out currency_symbol.
CURRENCY_SYMBOLS = {
    'USD': '$', 'CNY': '¥', 'RMB': '¥', 'JPY': '¥', 'EUR': '€', 'GBP': '£',
    'HKD': 'HK$', 'TWD': 'NT$', 'AUD': 'A$', 'CAD': 'C$', 'SGD': 'S$', 'KRW': '₩',
    'INR': '₹', 'RUB': '₽', 'BRL': 'R$', 'CHF': 'CHF ', 'SEK': 'kr ',
}


def symbol_for(currency, configured=None):
    """Symbol to print in front of an amount.

    An explicit currency_symbol in the config always wins; otherwise it is
    derived from the currency code, falling back to the code itself.
    """
    if configured:
        return configured
    return CURRENCY_SYMBOLS.get((currency or '').upper(), f'{currency} ' if currency else '$')


def _deep_merge(base, override):
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def find_config(explicit=None, data_dir=None):
    """Return the path of the config file to use, or None."""
    candidates = [
        explicit,
        os.environ.get(CONFIG_ENV),
        os.path.join(os.getcwd(), PROJECT_CONFIG),
        os.path.join(data_dir or os.path.expanduser('~/.dev-hours'), 'config.json'),
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def load_config(explicit=None, data_dir=None):
    """Merge DEFAULTS with the first config file found. Returns (config, path)."""
    path = find_config(explicit, data_dir)
    user = {}
    if path:
        with open(path) as f:
            user = json.load(f)
    return _deep_merge(DEFAULTS, user), path


def resolve_lang(lang):
    """Turn 'auto' (or a missing value) into a concrete language code."""
    if lang and lang != 'auto':
        return lang
    if not lang:
        return DEFAULTS['lang']
    env = (os.environ.get('LC_ALL') or os.environ.get('LANG') or '').lower()
    return 'zh' if ('zh' in env or 'cn' in env) else 'en'
