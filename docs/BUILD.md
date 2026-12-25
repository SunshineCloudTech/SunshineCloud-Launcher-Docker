# SunshineCloud Platform build and test

```bash
python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m sunshinecloud.cli --help
dpkg-buildpackage -us -uc -b
lintian ../sunshinecloud-platform_*.deb
```

GitHub Actions builds on Debian 12 and Debian 13 and publishes each `.deb` as a 14-day workflow artifact. Hardware and full installation acceptance remain environment-dependent. CI package builds and mocked service tests do not prove a complete target-host installation or a real application generation result.
