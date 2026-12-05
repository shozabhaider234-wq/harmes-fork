"""``hermes memd``: found by Hermes' memory-plugin CLI discovery while hermes-memd is the active provider."""

CLI_COMMAND = "memd"


def register_cli(parser):
    commands = parser.add_subparsers(dest="memd_command", required=True)
    reclaim = commands.add_parser(
        "reclaim", help="Remove copies of other profiles' memories that those profiles now hold (preview by default)")
    reclaim.add_argument("--apply", action="store_true",
                         help="Delete the listed records, after saving them under this profile's memd/reclaimed/")
    reclaim.set_defaults(func=_reclaim)
    reembed = commands.add_parser(
        "reembed", help="Move this profile's memories to another embedding model (preview by default)")
    reembed.add_argument("--model-dir", required=True, help="Folder with model.onnx and its tokenizer files")
    reembed.add_argument("--apply", action="store_true",
                         help="Build the new database and switch to it; stop this profile's memd first")
    reembed.set_defaults(func=_reembed)


def _reclaim(args):
    from hermes_constants import get_hermes_home

    from .profile_reclaim import reclaim

    return reclaim(get_hermes_home(), apply=args.apply)


def _reembed(args):
    from hermes_constants import get_hermes_home

    from .profile_reembed import reembed

    return reembed(get_hermes_home(), args.model_dir, apply=args.apply)
