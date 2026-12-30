#!/usr/bin/env python3
"""Fail-closed scan of the Cloudflare Pages artifact for common credential leaks."""
import pathlib, re, sys
root=pathlib.Path(sys.argv[1] if len(sys.argv)>1 else "dist")
if not root.is_dir(): raise SystemExit(f"missing static artifact: {root}")
patterns={
 "telegram_bot_token": re.compile(rb"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),
 "github_pat": re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,})\b"),
 "private_key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
 "aws_access_key": re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
}
forbidden={".env",".pem",".key",".p12",".pfx",".sqlite",".db",".log",".zip"}
errors=[]; scanned=0
for path in root.rglob("*"):
 if not path.is_file(): continue
 if path.name.lower() in forbidden or path.suffix.lower() in forbidden:
  errors.append(f"forbidden artifact file: {path.relative_to(root)}"); continue
 data=path.read_bytes(); scanned+=1
 for name,rx in patterns.items():
  if rx.search(data): errors.append(f"{name} detected in {path.relative_to(root)}")
if errors:
 print("\n".join(errors)); raise SystemExit(1)
print(f"PUBLIC ARTIFACT SCAN PASS: {scanned} files, no common credentials or private keys.")
