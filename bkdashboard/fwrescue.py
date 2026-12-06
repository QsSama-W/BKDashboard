"""Deprecated. The takeover feature was removed in 2.0.22.

The panel now only adds port allow rules to the system firewall and never
changes the default policy, so there is nothing to rescue from. This stub
stays so old unit files / command lines that reference it stay harmless.
"""


def main(argv=None):
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
