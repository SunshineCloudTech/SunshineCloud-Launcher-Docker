# Build and test

```bash
python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m sunshinecloud.cli --help
dpkg-buildpackage -us -uc -b
lintian ../sunshinecloud-core_*.deb
```

Hardware and Debian acceptance testing remain environment-dependent. No GPU, Debian 12/13 installation, or real application generation result should be reported until it is reproduced on the target host.
