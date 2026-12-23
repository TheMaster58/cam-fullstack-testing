"""An enterprise GitLab often has a certificate that only the company's computers trust."""

from __future__ import annotations

import asyncio
import ipaddress
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.config import Settings
from app.git_host.base import GitHostError, MRState
from app.git_host.gitlab import GitLabHost
from app.git_host.repo import ArtifactsRepo
from app.scripts import local_gitlab
from tests.git_host.conftest import BOT, SECRET

pytestmark = pytest.mark.gitlab


def make_certificates(folder: Path) -> tuple[Path, Path]:
    """A certificate authority, and a server's certificate with its key."""
    now = datetime.now(UTC)

    def name(text: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, text)])

    def build(subject: str, key: ec.EllipticCurvePrivateKey) -> x509.CertificateBuilder:
        return (
            x509.CertificateBuilder()
            .subject_name(name(subject))
            .issuer_name(name("Company CA"))
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=2))
        )

    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_usage = x509.KeyUsage(True, False, False, False, False, True, True, False, False)
    ca = (
        build("Company CA", ca_key)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(ca_usage, critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    issuer = x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key())
    server = (
        build("localhost", key)
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(issuer, critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    secret = key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    (folder / "ca.pem").write_bytes(ca.public_bytes(pem))
    (folder / "server.pem").write_bytes(server.public_bytes(pem) + secret)
    return folder / "ca.pem", folder / "server.pem"


@asynccontextmanager
async def https(certificate: Path) -> AsyncIterator[str]:
    """The local GitLab again, but encrypted."""

    async def copy(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
        try:
            while data := await source.read(2**16):
                target.write(data)
                await target.drain()
        except (OSError, ssl.SSLError):
            pass
        finally:
            target.close()

    async def connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        from_gitlab, to_gitlab = await asyncio.open_connection("localhost", 8929)
        await asyncio.gather(copy(reader, to_gitlab), copy(from_gitlab, writer))

    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(certificate)
    server = await asyncio.start_server(connect, "127.0.0.1", 0, ssl=context)
    try:
        yield f"https://localhost:{server.sockets[0].getsockname()[1]}"
    finally:
        server.close()


async def test_company_certificate(
    tmp_path: Path, settings: Settings, gitlab_project: local_gitlab.Project
) -> None:
    ca, server = make_certificates(tmp_path)
    (tmp_path / "first").mkdir()
    (tmp_path / "first/a.txt").write_text("1\n")
    async with https(server) as url:

        def configured(bundle: Path | None) -> Settings:
            values = {"gitlab_url": url, "gitlab_project": gitlab_project.path}
            secret = {"gitlab_token": gitlab_project.token, "gitlab_webhook_secret": SECRET}
            own = {"gitlab_ca_bundle": str(bundle) if bundle else None}
            return Settings.model_validate(settings.model_dump() | values | secret | own)

        for bundle in (ca, None):
            chosen = configured(bundle)
            async with httpx.AsyncClient(timeout=30, verify=chosen.gitlab_verify()) as http:
                host = chosen.gitlab(http)
                assert isinstance(host, GitLabHost)
                repo = ArtifactsRepo(tmp_path / f"mirror-{bool(bundle)}", host.remote, identity=BOT)
                if bundle is None:
                    with pytest.raises(GitHostError, match="cannot be reached"):
                        await host.get_mr(1)
                    with pytest.raises(GitHostError, match="cannot be reached"):
                        await repo.prepare()
                    continue
                await repo.prepare()
                await repo.push_first_commit(tmp_path / "first", "company", "First")
                async with repo.worktree(tmp_path / "work", "company", "change") as tree:
                    (tree.path / "a.txt").write_text("2\n")
                    sha = await tree.commit("Change")
                    assert sha
                    await tree.push()
                mr = await host.open_mr("change", "company", "A", "", [])
                assert (await host.merge(mr.iid, "M", sha)).state == MRState.merged
