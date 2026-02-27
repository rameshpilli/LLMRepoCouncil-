"""
RepoDebateCouncil — Stub Entry Point

Use:
    python -m backend.cli    # CLI mode
    python -m backend.main   # Web server mode
    ./start.sh               # Both backend + frontend
"""


def main():
    print("RepoDebateCouncil")
    print()
    print("  CLI mode:    python -m backend.cli --target <repo> --refs <ref1> [ref2] [ref3]")
    print("  Web mode:    python -m backend.main")
    print("  Full stack:  ./start.sh")
    print()
    print("Run with --help for all CLI options.")


if __name__ == "__main__":
    main()
