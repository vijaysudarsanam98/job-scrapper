import asyncio
import smtplib
import ssl
from email.message import EmailMessage


class SMTPEmailSender:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str = "",
        password: str = "",
        use_tls: bool = True,
        use_ssl: bool = False,
        timeout_seconds: float = 30.0,
    ) -> None:
        if use_tls and use_ssl:
            raise ValueError("SMTP TLS and SSL modes are mutually exclusive")
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._use_tls = use_tls
        self._use_ssl = use_ssl
        self._timeout_seconds = timeout_seconds

    async def send(
        self,
        *,
        sender: str,
        recipients: list[str],
        subject: str,
        html_body: str,
        plain_body: str,
    ) -> None:
        if not recipients:
            raise ValueError("At least one email recipient is required")

        message = EmailMessage()
        message["From"] = sender
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject
        message.set_content(plain_body)
        message.add_alternative(html_body, subtype="html")
        await asyncio.to_thread(self._send_sync, message)

    def _send_sync(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        smtp_class = smtplib.SMTP_SSL if self._use_ssl else smtplib.SMTP
        kwargs = {"host": self._host, "port": self._port, "timeout": self._timeout_seconds}
        if self._use_ssl:
            kwargs["context"] = context

        with smtp_class(**kwargs) as smtp:
            if self._use_tls:
                smtp.starttls(context=context)
            if self._username:
                smtp.login(self._username, self._password)
            smtp.send_message(message)
