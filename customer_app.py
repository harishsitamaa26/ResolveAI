"""ResolveAI Customer portal."""
from ui.customer.dashboard import render
from ui.shared.shell import run


def main():
    run("Customer", "Customer portal", render)


if __name__ == "__main__":
    main()
