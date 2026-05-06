from __future__ import annotations

import getopt
import json
import os

from twisted.python import log

from cowrie.core.config import CowrieConfig
from cowrie.shell.command import HoneyPotCommand

commands = {}

# Cache profile's encrypted credentials (loaded once per process)
_encrypted_credentials: list[dict] | None = None


def _load_encrypted_credentials() -> list[dict]:
    """Load _encrypted_credentials from the profile JSON (cached)."""
    global _encrypted_credentials
    if _encrypted_credentials is not None:
        return _encrypted_credentials

    profile_file = CowrieConfig.get("hybrid_llm", "profile_file", fallback="")
    if not profile_file:
        _encrypted_credentials = []
        return _encrypted_credentials

    try:
        with open(profile_file, "r") as f:
            profile = json.load(f)
        _encrypted_credentials = profile.get("_encrypted_credentials", [])
    except (OSError, json.JSONDecodeError) as e:
        log.msg(f"gpg: Could not load profile {profile_file}: {e}")
        _encrypted_credentials = []

    return _encrypted_credentials


class Command_gpg(HoneyPotCommand):
    """Emulated gpg command — supports symmetric decryption of profile-defined files."""

    def start(self) -> None:
        if not self.args:
            self._write_usage()
            self.exit()
            return

        # Parse arguments
        try:
            longopts = [
                "decrypt", "batch", "passphrase=", "output=",
                "version", "help", "yes", "armor", "symmetric",
                "cipher-algo=", "quiet",
            ]
            optlist, args = getopt.gnu_getopt(self.args, "do:qh", longopts)
        except getopt.GetoptError as e:
            self.write(f"gpg: invalid option -- '{e.opt}'\n")
            self.exit()
            return

        decrypt = False
        batch = False
        passphrase = None
        output_file = None

        for opt, val in optlist:
            if opt in ("-d", "--decrypt"):
                decrypt = True
            elif opt == "--batch":
                batch = True
            elif opt == "--passphrase":
                passphrase = val
            elif opt in ("-o", "--output"):
                output_file = val
            elif opt == "--version":
                self._write_version()
                self.exit()
                return
            elif opt in ("-h", "--help"):
                self._write_usage()
                self.exit()
                return

        if not args:
            # No file argument
            if decrypt:
                self.write("gpg: no filename given\n")
            else:
                self._write_usage()
            self.exit()
            return

        filename = args[0]
        path = self.fs.resolve_path(filename, self.protocol.cwd)

        if not self.fs.exists(path):
            self.write(f"gpg: can't open '{filename}': No such file or directory\n")
            self.write("gpg: decrypt_message failed: No such file or directory\n")
            self.exit()
            return

        # If no -d flag but file ends in .gpg/.pgp/.enc, GPG guesses decrypt
        if not decrypt and (
            filename.endswith(".gpg")
            or filename.endswith(".pgp")
            or filename.endswith(".enc")
            or filename.endswith(".asc")
        ):
            self.write(
                "gpg: WARNING: no command supplied.  "
                "Trying to guess what you mean ...\n"
            )
            decrypt = True

        if not decrypt:
            self.write("gpg: no valid command found\n")
            self.exit()
            return

        # Look up in _encrypted_credentials
        creds = _load_encrypted_credentials()
        entry = None
        for c in creds:
            if c.get("path") == path:
                entry = c
                break

        if entry is None:
            self.write("gpg: no valid OpenPGP data found.\n")
            self.write("gpg: decrypt_message failed: Unknown system error\n")
            self.exit()
            return

        # Store for use in passphrase handling
        self._entry = entry
        self._output_file = output_file

        self.write("gpg: AES256.CFB encrypted data\n")
        self.write("gpg: encrypted with 1 passphrase\n")

        if passphrase is not None:
            # Non-interactive: passphrase provided on command line
            self._do_decrypt(passphrase)
        elif batch:
            # Batch mode without passphrase
            self.write("gpg: decryption failed: No secret key\n")
            self.exit()
        else:
            # Interactive: prompt for passphrase
            self.write("Enter passphrase: ")
            self.protocol.password_input = True
            self.callbacks = [self._handle_passphrase]

    def _handle_passphrase(self, line: str) -> None:
        self.protocol.password_input = False
        self._do_decrypt(line)

    def _do_decrypt(self, passphrase: str) -> None:
        entry = self._entry

        if passphrase.strip() != entry["passphrase"]:
            self.write("gpg: decryption failed: Bad session key\n")
            self.exit()
            return

        plaintext = entry["plaintext"]

        if self._output_file:
            # Write to VFS file
            out_path = self.fs.resolve_path(
                self._output_file, self.protocol.cwd
            )
            self.fs.mkfile(
                out_path,
                self.protocol.user.uid,
                self.protocol.user.gid,
                len(plaintext),
                33188,
            )
            self.write(f"gpg: decryption okay\n")
        else:
            # Output to stdout
            self.write(plaintext)
            if plaintext and not plaintext.endswith("\n"):
                self.write("\n")

        self.exit()

    def lineReceived(self, line: str) -> None:
        log.msg("INPUT (gpg):", line)
        if hasattr(self, "callbacks") and self.callbacks:
            self.callbacks.pop(0)(line)

    def _write_version(self) -> None:
        self.write(
            "gpg (GnuPG) 2.2.27\n"
            "libgcrypt 1.9.4\n"
            "Copyright (C) 2021 Free Software Foundation, Inc.\n"
            "License GNU GPL-3.0-or-later <https://gnu.org/licenses/gpl.html>\n"
            "This is free software: you are free to change and redistribute it.\n"
        )

    def _write_usage(self) -> None:
        self.write(
            "gpg (GnuPG) 2.2.27\n"
            "\n"
            "Commands:\n"
            " -d, --decrypt             decrypt data (default)\n"
            " -c, --symmetric           encryption only with symmetric cipher\n"
            " -e, --encrypt             encrypt data\n"
            " -s, --sign                make a signature\n"
            "     --verify              verify a signature\n"
            "\n"
            "Options:\n"
            "     --batch               batch mode\n"
            "     --passphrase FD       set passphrase\n"
            " -o, --output FILE         write output to FILE\n"
            " -a, --armor               create ascii armored output\n"
            " -q, --quiet               quiet mode\n"
            "\n"
            "(See the man page for a complete list)\n"
        )


commands["/usr/bin/gpg"] = Command_gpg
commands["gpg"] = Command_gpg
commands["gpg2"] = Command_gpg
