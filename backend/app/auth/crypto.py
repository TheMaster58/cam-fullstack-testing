from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class TokenCipher:
    """Encrypts users' GitHub tokens for the database. `keys` as in CAM_SECRET_KEY, newest first."""

    def __init__(self, keys: str) -> None:
        self._fernet = MultiFernet([Fernet(key.strip()) for key in keys.split(",") if key.strip()])

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str | None:
        """None if the key it was encrypted with is gone. The user then has to sign in again."""
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken:
            return None
