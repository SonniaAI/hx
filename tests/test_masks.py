"""What must not reach the outbox. Every secret here is made up."""
import os
import random
import string
import unittest
from unittest import mock

from hx import masks

R = random.Random(7)


def some(n, alphabet=string.ascii_letters + string.digits):
    return "".join(R.choice(alphabet) for _ in range(n))


HEX, UP = "0123456789abcdef", string.ascii_uppercase + string.digits
TOKENS = {
    "openai": "sk-" + some(48), "openai project": "sk-proj-" + some(60) + "-_" + some(20), "openai service": "sk-svcacct-" + some(50), "anthropic": "sk-ant-api03-" + some(80) + "-" + some(8) + "AA",
    "openrouter": "sk-or-v1-" + some(64, HEX), "aws id": "AKIA" + some(16, UP), "aws session id": "ASIA" + some(16, UP), "github": "ghp_" + some(36), "github app": "ghs_" + some(36), "github fine": "github_pat_" + some(22) + "_" + some(59),
    "gitlab": "glpat-" + some(20), "gitlab deploy": "gldt-" + some(20), "slack bot": "xoxb-" + some(12, string.digits) + "-" + some(12, string.digits) + "-" + some(24), "slack user": "xoxp-" + some(30), "slack app": "xapp-1-" + some(40),
    "stripe": "sk_live_" + some(24), "stripe restricted": "rk_live_" + some(24), "stripe webhook": "whsec_" + some(32), "google": "AIza" + some(35), "google oauth": "ya29." + some(60), "google client": "GOCSPX-" + some(28),
    "npm": "npm_" + some(36), "pypi": "pypi-AgEIcHlwaS5vcmc" + some(80), "jwt": "eyJ" + some(20) + ".eyJ" + some(40) + "." + some(43), "huggingface": "hf_" + some(34), "hx": "hxk_" + some(32), "sendgrid": "SG." + some(22) + "." + some(43),
}
PASSWORD = "Tr0ub4dor&3x"


class Masks(unittest.TestCase):
    def gone(self, text, *secrets):
        out = masks.mask(text, [])
        for s in secrets:
            self.assertNotIn(s, out, text)
        return out

    def test_more_places_where_a_password_stands(self):
        for text in ("+DB_PASS=Sommer2024", "DB_PASS: Sommer2024", 'const dbPass = "Sommer2024"', 'pw = "Sommer2024"', "PASS=Sommer2024 ./run", "curl -H 'apikey: Sommer2024' a", 'curl -H "PRIVATE-TOKEN: Sommer2024" a', "https://a.example/x?v=1&sig=Sommer2024Sommer", "docker login -u bob -p Sommer2024 a.example",
                     "sshpass -p Sommer2024 ssh a", "redis-cli -h a -a Sommer2024 ping", "echo Sommer2024 | docker login --password-stdin", 'echo "Sommer2024" | sudo -S ls', "machine a login bob password Sommer2024", "my api key is Sommer2024", "<password>Sommer2024</password>", '<add key="Password" value="Sommer2024" />',
                     "set -x TOKEN Sommer2024", "kubectl create secret generic a --from-literal=pw=Sommer2024"):
            self.assertNotIn("Sommer2024", masks.mask(text, []), text)
        for text in ("max_tokens=4096", '"max_tokens": 4096,', "token_count = 1200", "--token-limit 500", "passed=12 failed=0", "bypass: 12", "compass = 3", "the token is expired", "echo $PW | docker login --password-stdin", "docker login -p $PW", 'curl -H "X-Token: $TOKEN" a', "https://a.example/?key=short"):
            self.assertEqual(masks.mask(text, []), text)

    def test_keys_of_more_services(self):
        x = "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGH"
        for key in (f"xai-{x}", f"gsk_{x}", f"pplx-{x}", f"r8_{x}", "sbp_" + "0123456789" * 4, f"lin_api_{x}", f"ntn_{x}", f"secret_{x}", "PMAK-" + "a1" * 12 + "-" + "b2" * 17, "key-" + "a1" * 16, f"cfut_{x}", f"ATATT3xFfGF0{x}", f"EAA{x}", f"fly_{x}", f"FlyV1 fm2_{x}", f"https://discord.com/api/webhooks/123456/{x}"):
            self.assertNotIn(key[-20:], masks.mask(f"use {key} here", []), key)

    def test_tokens_of_services_wherever_they_stand(self):
        for name, t in TOKENS.items():
            with self.subTest(name):
                for form in ("{}", 'client = Client("{}")', "curl -H 'X-Any: {}' https://api.example.com", "+  value: {}", "https://example.com/?a={}&b=1", "see `{}`.", '{{"x":"{}"}}'):
                    self.gone(form.format(t), t)

    def test_slack_webhook(self):
        path = f"T{some(8, UP)}/B{some(8, UP)}/{some(24)}"
        self.gone(f"curl https://hooks.slack.com/services/{path}", path)

    def test_values_after_a_telling_name(self):
        v = "hunter2horse"
        for form in ("password={}", "PASSWORD={}", "export DB_PASSWORD={}", "DB_PASSWORD='{}'", 'password = "{}"', "password: {}", '"password": "{}"', "'secret' => '{}'", "client_secret={}", "https://x.example/?token={}&y=1", "token := \"{}\"",
                     "--password {}", "--api-key={}", "--token '{}'", "+AWS_SECRET_ACCESS_KEY={}", "-  api_key: {}", "spring.datasource.password={}", "config['password'] = '{}'", "apiKey: '{}',", "PGPASSWORD={} psql -h db", "mysql -u me -p{} shop",
                     "curl -u me:{} https://x.example", "Authorization: Bearer {}", "Authorization: Basic {}", "the password is {}!", "password=b'{}'", '- name: DB_PASSWORD\n  password: "{}"'):
            with self.subTest(form):
                self.gone(form.format(v), v)

    def test_url_with_a_password(self):
        for form in ("postgres://shop:{}@db.example.com:5432/shop", "https://me:{}@github.com/a/b.git", "redis://:{}@cache:6379/0", "mongodb+srv://a:{}@c.example.net/x", "amqp://u:{}@h"):
            for v in ("s3cr3tpw", "p@ss-w0rd"):
                out = self.gone(form.format(v), v)
                self.assertRegex(out, r"@(db|github|cache|c|h)")
        self.gone(f"https://{TOKENS['github']}@github.com/a/b", TOKENS["github"])

    def test_long_random_values_after_a_name_like_key(self):
        for form in ("key: {}", "SESSION_KEY = {}", '"signature": "{}"', "cookie={}", "x-auth: {}", "salt: '{}'"):
            for v in (some(40), some(40, HEX), some(30) + "+/" + some(10) + "=="):
                with self.subTest(form):
                    self.gone(form.format(v), v)

    def test_private_keys(self):
        lines = [some(64) for _ in range(6)]
        for kind in ("RSA PRIVATE KEY", "OPENSSH PRIVATE KEY", "PRIVATE KEY", "EC PRIVATE KEY", "ENCRYPTED PRIVATE KEY"):
            pem = "\n".join([f"-----BEGIN {kind}-----", *lines, f"-----END {kind}-----"])
            self.gone(f"here:\n{pem}\nthanks", *lines)
            diff = "\n".join("+" + x for x in pem.split("\n"))
            out = self.gone(diff + "\n+after", *lines)
            self.assertEqual(out.count("\n"), diff.count("\n") + 1, "a diff keeps its number of lines")
            self.assertTrue(out.endswith("\n+after"))
            self.assertTrue(all(x[:1] == "+" for x in out.split("\n")), out)
        self.gone(f"-----BEGIN RSA PRIVATE KEY-----\n{lines[0]}\n{lines[1]}", *lines[:2])  # the end was cut off
        self.gone(f"@@ -4,3 +4,3 @@\n {lines[0]}\n-{lines[1]}\n+{lines[2]}", *lines[:3])  # only the middle of a key
        self.gone(f"key = \"-----BEGIN PRIVATE KEY-----\\n{lines[0]}\\n-----END PRIVATE KEY-----\"", lines[0])

    def test_people(self):
        with mock.patch.object(masks, "_user", lambda: "mheinrich"), mock.patch.dict(os.environ, {"HOME": "/home/mheinrich"}):
            out = masks.mask("mheinrich wrote /home/mheinrich/shop/a.py, mail m.heinrich+x@firma.example.de, C:\\Users\\mheinrich\\x, /Users/anna/y", [])
        self.assertEqual(out, "<user> wrote ~/shop/a.py, mail <email>, C:\\Users\\<user>\\x, /Users/<user>/y")

    def test_known_values(self):
        with mock.patch.dict(os.environ, {"SHOP_API_KEY": "plain-words-only"}):
            self.assertNotIn("plain-words-only", masks.mask("it is plain-words-only, really"))

    def test_code_stays_code(self):
        for text in ("def login(user: str, password: str) -> bool:", "interface A {\n  password: string;\n  token: string | null;\n}", "token = get_token(user)", "password = os.environ['DB_PASSWORD']", "const token = process.env.TOKEN",
                     "git clone git@github.com:sonnia/hx.git", "npm install react@18.2.0", "for key in keys: print(key)", "the token expires after an hour", "tokens = tokenizer.encode(text)", "monkey = 'banana'", "sort(key=lambda x: x.name)",
                     "commit 5e8a2fe0c1b2a3948576a1b2c3d4e5f60718293a", "password: ${{ secrets.DB }}", "@app.route('/x')", "primary_key=True", "integrity sha256 of the file"):
            with self.subTest(text):
                self.assertEqual(masks.mask(text, []), text)

    def test_names_of_files(self):
        for name in (".env", ".env.local", "app/.env.production", "prod.env", "certs/server.pem", "a.key", "id_rsa", ".ssh/config", "gcp-credentials.json", "k8s/secret.yaml", "secrets/db.txt", "x.p12", ".npmrc", ".netrc", "CLIENT_SECRET.json", "home/.aws/config"):
            self.assertTrue(masks.secret_file(name), name)
        for name in ("src/a.ts", "README.md", "environment.py", "keys.py", "src/monkey.ts", "docs/env.md"):
            self.assertFalse(masks.secret_file(name), name)

    def test_a_text_file_that_is_called_token(self):
        for name in ("token.txt", "conf/api_key.txt", "db-passwords.txt"):
            self.assertTrue(masks.secret_file(name), name)
        for name in ("tokens.py", "token", "tokenizer.txt", "password_reset.txt", "notes.txt"):
            self.assertFalse(masks.secret_file(name), name)

    def test_a_command_that_writes_a_secret_file(self):
        for text in ("cat > .env <<'EOF'\nMODE=blue-horse\nEOF", "echo blue-horse > .env", "echo 'MODE=blue-horse' >> app/.env", "printf \"%s\" \"blue-horse\" > certs/a.pem", "MODE=blue-horse && echo $MODE > .env"):
            self.assertNotIn("blue-horse", masks.command(text), text)
        self.assertEqual(masks.command("cat > a.py <<'EOF'\nx = 1\nEOF"), "cat > a.py <<'EOF'\nx = 1\nEOF")

    def test_separator_prefilter_keeps_long_keys(self):
        value = some(64)
        name = "a" * 60 + "encryption_key" + "z" * 40
        for text in (f"{name}={value}", f'config["{name}"] := "{value}"',
                     f"{name}        => '{value}'", f"--{'b'*30}encryption_key{'q'*20} {value}",
                     f"{'x'*60}authorization{'z'*40}: {value}"):
            self.assertNotIn(value, masks.mask(text, []))

    def test_it_is_fast(self):
        import time
        text = "\n".join(f"+    const value{i} = compute(token, key_{i}, \"{some(12)}\");" for i in range(8000)) + "\n" + "a" * 200_000 + "\n" + "key-" * 30_000 + "\n" + some(100_000)
        began = time.process_time()
        masks.mask(text, [])
        self.assertLess(time.process_time() - began, 10)  # CPU time, not time waiting for a hosted runner


if __name__ == "__main__":
    unittest.main()
