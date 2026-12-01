#!/usr/bin/env python3
"""Show recorded evaluation progress for stages 1, 2, and 3."""
if __package__:
    from .common import collect, markdown, parser
else:
    from common import collect, markdown, parser


def main(argv=None):
    p = parser(__doc__)
    args = p.parse_args(argv)
    try:
        rows = collect(args)
    except ValueError as exc:
        p.error(str(exc))
    print(markdown(rows, status_only=True))
    print(f'{len(rows)} evaluation records')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
