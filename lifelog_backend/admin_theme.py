"""Look and feel of the owner admin (django-unfold), using the app's palette.

Colors come from the Flutter app's AppPalette:
  light primary #5A62D6, dark primary #7A82E4, surfaces #F6F7FB / #121314.
This file only changes how the admin LOOKS. It does not touch login, sessions
or what data the admin can see.
"""
from django.templatetags.static import static
from django.urls import reverse_lazy

UNFOLD = {
    "SITE_TITLE": "LifeLog admin",
    "SITE_HEADER": "LifeLog admin",
    "SITE_SUBHEADER": "Accounts",
    "SITE_SYMBOL": "shield_person",
    "SITE_URL": None,
    "SHOW_HISTORY": False,
    "SHOW_VIEW_ON_SITE": False,
    "BORDER_RADIUS": "14px",
    "STYLES": [lambda request: static("admin_theme/lifelog.css")],
    "COLORS": {
        # Neutrals follow the app: background / surface / border / text.
        "base": {
            "50": "#F6F7FB",
            "100": "#EEF0F6",
            "200": "#E1E4EC",
            "300": "#C5CBD8",
            "400": "#9AA3B5",
            "500": "#6B7587",
            "600": "#5B6475",
            "700": "#2C3646",
            "800": "#212833",
            "900": "#1B1F26",
            "950": "#121314",
        },
        # Indigo accent: 600 is the light-mode primary, 400 the dark-mode one.
        "primary": {
            "50": "#ECEEFC",
            "100": "#DDE0F9",
            "200": "#C3C8F4",
            "300": "#A2A9EC",
            "400": "#7A82E4",
            "500": "#6770DC",
            "600": "#5A62D6",
            "700": "#474FBD",
            "800": "#3B4297",
            "900": "#343A78",
            "950": "#222540",
        },
        "font": {
            "subtle-light": "var(--color-base-500)",
            "subtle-dark": "var(--color-base-400)",
            "default-light": "#12141A",
            "default-dark": "#F4F5FD",
            "important-light": "#12141A",
            "important-dark": "#F4F5FD",
        },
    },
    # Only accounts and preferences are shown. No content tables exist here.
    "SIDEBAR": {
        "show_search": False,
        "show_all_applications": False,
        "navigation": [
            {
                "title": "Manage",
                "separator": False,
                "items": [
                    {
                        "title": "Accounts",
                        "icon": "group",
                        "link": reverse_lazy("admin:api_user_changelist"),
                    },
                    {
                        "title": "Preferences",
                        "icon": "tune",
                        "link": reverse_lazy("admin:api_usersettings_changelist"),
                    },
                ],
            },
        ],
    },
}