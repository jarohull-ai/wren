# Voice-closure wheels (V36)

The 10 transitive wheels the offline voice install was missing (V36, Nov 18):
the voice packages import fine on a fresh machine only when these are in the
zip — without them the offline install fails partway and Wren reports voice
packages missing. Each wheel is SHA-256-verified at pack time against this
table (the table was itself checked against the SHA-256 PyPI published for
each wheel). Linux: the 10 in wheels/linux. Windows: the same 10 in
windows form in wheels/win, plus the Windows-only pieces pywin32 (cp312 +
cp313), comtypes and pypiwin32 that pyttsx3 declares on Windows, and the
cp313 websockets wheel. mpmath is 1.3.0, NOT 1.4.1 — sympy 1.14.0 requires
mpmath<1.4, and 1.4.1 breaks the install.

V40.1 update (Nov 24, 2026): 10 more rows — the full voice set
for Python 3.12 at the newest versions (vosk 0.3.41, numpy
2.5.5, onnxruntime 1.32.0 Windows / 1.28.0 Linux,
charset-normalizer 3.5.3, certifi 2026.11.20, packaging 26.4).
The py-any rows (certifi, packaging) are byte-identical in both
folders. The zip now carries both the old and the new versions
of 6 packages (certifi, charset-normalizer, numpy, onnxruntime,
packaging, vosk) — pip picks the newer, which is the set the
offline install was verified with. Count: 35 table rows, 37
files (16 Linux + 21 Windows).

| wheel | bytes | sha256 |
| --- | --- | --- |
| `websockets-17.4-cp312-cp312-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl` | 226321 | `9ae1429ee9e52b139167ed0169757806a27ed7307e942e8c62037a9184e9843b` |
| `coloredlogs-15.0.1-py2.py3-none-any.whl` | 46018 | `612ee75c546f53e92e70049c9dbfcc18c935a2b9a53b66085ce9ef6a6e5c0934` |
| `flatbuffers-25.12.19-py2.py3-none-any.whl` | 26661 | `7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4` |
| `packaging-26.3-py3-none-any.whl` | 129956 | `d7193f7c8e4e93f444fde0262bf90af30e16fa0ad0ad44cb553c87339b23cd1c` |
| `protobuf-7.36.2-cp310-abi3-manylinux2014_x86_64.whl` | 343223 | `89f23aa53c24553a2416fd4fd1ec06f74fa42b14b546d8883128813f775bbfd2` |
| `sympy-1.14.0-py3-none-any.whl` | 6299353 | `e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5` |
| `pathvalidate-3.3.1-py3-none-any.whl` | 24305 | `5263baab691f8e1af96092fa5137ee17df5bdfbd6cff1fcac4d6ef4bc2e1735f` |
| `pycparser-3.12-py3-none-any.whl` | 62600 | `a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e` |
| `humanfriendly-10.0-py2.py3-none-any.whl` | 86794 | `1697e1a8a8f550fd43c2865cd84542fc175a61dcb779b6fee18cf6b6ccba1477` |
| `mpmath-1.3.0-py3-none-any.whl` | 536198 | `a0b2b9fe80bbcd81a6647ff13108738cfb482d481d826cc0e02f5b35e5c88d2c` |
| `websockets-17.4-cp312-cp312-win_amd64.whl` | 219561 | `dde9cd67f18803949ebf96de8aba12b8ec5ee3115e34c75a2db85a3b0a6c20d5` |
| `websockets-17.4-cp313-cp313-win_amd64.whl` | 219560 | `203e42eb77e06f85778a908b34c5ad032f34e98a68ef33920d6685c1e65a9420` |
| `protobuf-7.36.2-cp310-abi3-win_amd64.whl` | 456514 | `a300819d441e078a5608c0d3c709796bb548136058fda017ae51d425b44fd353` |
| `pywin32-312-cp312-cp312-win_amd64.whl` | 6914841 | `b457f6d628a47e8a7346ce22acb7e1a46a4a78b52e1d17e1af56871bd19a93bc` |
| `pywin32-312-cp313-cp313-win_amd64.whl` | 6914298 | `c53e878d15a1c44788082bfe712a905433473aa38f86375b7cf8b45e3acbaaf9` |
| `comtypes-1.5.0-py3-none-any.whl` | 325563 | `c648ed3b243b1eb3b7cb893a873d1b35104ca1c8922061f4b1efafeb255bacb5` |
| `pypiwin32-223-py3-none-any.whl` | 1674 | `67adf399debc1d5d14dffc1ab5acacb800da569754fafdc576b2a039485aa775` |
| `coloredlogs-15.0.1-py2.py3-none-any.whl` | 46018 | `612ee75c546f53e92e70049c9dbfcc18c935a2b9a53b66085ce9ef6a6e5c0934` |
| `flatbuffers-25.12.19-py2.py3-none-any.whl` | 26661 | `7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4` |
| `packaging-26.3-py3-none-any.whl` | 129956 | `d7193f7c8e4e93f444fde0262bf90af30e16fa0ad0ad44cb553c87339b23cd1c` |
| `sympy-1.14.0-py3-none-any.whl` | 6299353 | `e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5` |
| `pathvalidate-3.3.1-py3-none-any.whl` | 24305 | `5263baab691f8e1af96092fa5137ee17df5bdfbd6cff1fcac4d6ef4bc2e1735f` |
| `pycparser-3.12-py3-none-any.whl` | 62600 | `a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e` |
| `humanfriendly-10.0-py2.py3-none-any.whl` | 86794 | `1697e1a8a8f550fd43c2865cd84542fc175a61dcb779b6fee18cf6b6ccba1477` |
| `mpmath-1.3.0-py3-none-any.whl` | 536198 | `a0b2b9fe80bbcd81a6647ff13108738cfb482d481d826cc0e02f5b35e5c88d2c` |
| `charset_normalizer-3.5.3-cp312-cp312-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl` | 257134 | `e5e4785d8a0adeadfbdf75f4efc357911842674651cbafd7e97f69b11ec3cbc6` |
| `numpy-2.5.5-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` | 15720599 | `704d819265e5d1064d932968e9ee85fff2103ccc78c05b878c06943ba27b8507` |
| `onnxruntime-1.28.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` | 19214257 | `0a83bdb70d143cede762b677789bf2a7acca54b3fb82565601d5c30695aa933c` |
| `vosk-0.3.41-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.whl` | 7172803 | `671a02cbdaaa2435e15730ecca47f3a281463f58370256d8a01cc5c7318da572` |
| `charset_normalizer-3.5.3-cp312-cp312-win_amd64.whl` | 214472 | `40b2ba91f0851aa864994b3c7022e4d96d09026717e6a72e44410d6fb3a74a13` |
| `numpy-2.5.5-cp312-cp312-win_amd64.whl` | 12580189 | `919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30` |
| `onnxruntime-1.32.0-cp312-cp312-win_amd64.whl` | 16698767 | `efe7456952c243a05a53d5b8732953625144642c2f3989094277f6217f0c0c40` |
| `vosk-0.3.41-py3-none-win_amd64.whl` | 12194377 | `3e30a53502588536fc351cb8a335ed04794affad0545ae4815f2351465980883` |
| `certifi-2026.11.20-py3-none-any.whl` | 127913 | `7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f` |
| `packaging-26.4-py3-none-any.whl` | 140049 | `81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2` |
