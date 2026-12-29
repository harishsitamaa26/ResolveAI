"""ResolveAI Admin and support operations."""
from ui.admin.dashboard import render
from ui.shared.shell import run


def main():
    run("Supervisor", "Admin and support operations", render)


if __name__ == "__main__":
    main()
