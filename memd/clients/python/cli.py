"""``hermes memd``: found by Hermes' memory-plugin CLI discovery while hermes-memd is the active provider."""

CLI_COMMAND = "memd"


def register_cli(parser):
    commands = parser.add_subparsers(dest="memd_command", required=True)
    reclaim = commands.add_parser(
        "reclaim", help="Remove copies of other profiles' memories that those profiles now hold (preview by default)")
    reclaim.add_argument("--apply", action="store_true",
                         help="Delete the listed records, after saving them under this profile's memd/reclaimed/")
    reclaim.set_defaults(func=_reclaim)


def _reclaim(args):
    from hermes_constants import get_hermes_home

    from .profile_reclaim import reclaim

    return reclaim(get_hermes_home(), apply=args.apply)
