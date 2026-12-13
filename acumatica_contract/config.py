import argparse
import os
from pathlib import Path
import string

from . import MAX_CALL_SECONDS, decode_json


def parse_config(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--config", type=Path, help="Local JSON configuration path")
    args = parser.parse_args()
    return args.config or Path(os.environ.get("ACUMATICA_MCP_CONFIG", ".local/config.json"))


class Config:
    def __init__(self, path):
        self.path = Path(path).resolve()
        try:
            with self.path.open("rb") as file:
                data = decode_json(file.read(65537))
        except FileNotFoundError as error:
            raise ValueError("The local configuration file does not exist. Create it from the example "
                             "file or run the backend start script once; it creates the file.") from error
        except (OSError, ValueError, RecursionError) as error:
            raise ValueError("Cannot read the local JSON configuration.") from error
        if not isinstance(data, dict):
            raise ValueError("The configuration must be a JSON object.")
        self.data = data
        self.port = data.get("port", 8766)
        self.timeout = data.get("request_timeout_seconds", 45)
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("port must be an integer from 1 to 65535.")
        if type(self.timeout) is not int or not 1 <= self.timeout <= MAX_CALL_SECONDS:
            raise ValueError(f"request_timeout_seconds must be from 1 to {MAX_CALL_SECONDS}.")

    def local_path(self, value):
        return (self.path.parent / Path(value)).resolve()

    def token(self):
        path = self.data.get("token_file")
        if not isinstance(path, str) or not path:
            raise ValueError("Set token_file to a locally provisioned token file.")
        try:
            with self.local_path(path).open("r", encoding="ascii") as file:
                token = file.read(257).strip()
        except (OSError, UnicodeError) as error:
            raise ValueError("Cannot read token_file with the current account.") from error
        alphabet = string.ascii_letters + string.digits + "-_"
        if not 32 <= len(token) <= 256 or any(character not in alphabet for character in token):
            raise ValueError("token_file must contain a random URL-safe token of 32 to 256 characters.")
        return token
