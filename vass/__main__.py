import uvicorn

from . import config


def main():
    uvicorn.run("vass.server:app", host="0.0.0.0", port=config.PORT, log_level="info")


if __name__ == "__main__":
    main()
