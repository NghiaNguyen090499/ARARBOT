from django.contrib.staticfiles.apps import StaticFilesConfig


class ChatDashStaticFilesConfig(StaticFilesConfig):
    """Static files app config with hardened collect-time ignore patterns.

    Anything matched here can never reach STATIC_ROOT, and therefore can never
    be served by nginx's public ``location /static/`` block. The patterns live
    here rather than as ``--ignore`` flags because collectstatic is invoked from
    nine different deploy scripts.
    """

    ignore_patterns = [
        *StaticFilesConfig.ignore_patterns,
        # Editor / CI / manual backups
        "*.bak",
        "*.bak.*",
        "*.backup",
        "*.backup.*",
        "*.orig",
        "*.rej",
        "*~",
        "*.swp",
        # Data dumps that must never be public
        "*.dump",
        "*.sql",
        "*.sqlite3",
        "*.log",
        "*.env",
        ".env*",
        # OS cruft
        ".DS_Store",
        "Thumbs.db",
    ]
