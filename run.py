"""Local entry point for the job application tracker."""

from web import create_app

HOST = "127.0.0.1"
DEBUG = False


def main():
    app = create_app()
    app.run(host=HOST, debug=DEBUG)


if __name__ == "__main__":
    main()
