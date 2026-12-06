"""A certificate of a throwaway authority for loopback hosts: the files a server loads and the authority file a client
trusts to accept it."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

import trustme

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


@dataclass(frozen=True)
class ServedCertificate:
    key_file: Path
    certificate_file: Path
    authority_file: Path

    @classmethod
    def in_directory(cls, directory: Path) -> ServedCertificate:
        return cls(directory / "key.pem", directory / "certificate.pem", directory / "authority.pem")

    @classmethod
    def write(cls, directory: Path, hosts: Sequence[str]) -> ServedCertificate:
        """A fresh authority and its certificate for `hosts` (names or addresses), written to `directory`."""
        authority = trustme.CA(key_type=trustme.KeyType.ECDSA)
        issued = authority.issue_cert(*hosts, key_type=trustme.KeyType.ECDSA)
        files = cls.in_directory(directory)
        issued.private_key_pem.write_to_path(files.key_file)
        issued.cert_chain_pems[0].write_to_path(files.certificate_file)
        authority.cert_pem.write_to_path(files.authority_file)
        return files
