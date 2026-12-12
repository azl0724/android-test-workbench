# Read-only 37.0.1 distribution audit: no new pin admitted

Source: [Google versioned archive](https://dl.google.com/android/repository/platform-tools_r37.0.1-darwin.zip).
The existing download hashes to the [revised cask checksum](https://github.com/Homebrew/homebrew-cask/blob/2c260110e51e945fb97bf7ec263db3c1d9a6d6ae/Casks/a/android-platform-tools.rb)
`ee39ad5967e95c2a07f04dbcbde96b1a0c916ba376096db5d2f498b7727a5d1d`.
The [original cask](https://github.com/Homebrew/homebrew-cask/blob/bb4b2aebdeb719308d9f2c0c2f5f0c4480879f4e/Casks/a/android-platform-tools.rb)
lists a different ZIP, `7d009f4fb1a70ecaa52937ef4d68f5180c9578e9502fb985f000b50e01b4c9e2`;
its bytes were not retrieved. The revised ZIP extracts to a platform-tools
payload tree digest of `190b9440f99a579ee7bc94663903ab73a710d300bc6872dd008f1bd270d2624b`.
The preserved reference tree is `553e678838c8d6dec1f032d195e6cb4cbcf048c29f46c54f19025dfc9ed3163f`.
The installed PATH-client sample matches those reference payload bytes, plus
regular non-executable package.xml. This observation is not a claim about
another SDK selected by an operator or about the listener.
All nine Mach-O files in each compared payload passed strict all-architecture
Google LLC team signature verification on this host. The eight additional
executables/libraries were not used to identify the listening process.

| file | mode (both) | revised official SHA-256 | installed PATH-client payload SHA-256 |
|---|---|---|---|
| `NOTICE.txt` | 0644 | `356cc66516060e4da6bdc53e6f0bbb8e8101673f326b73c68d535eddd04dd7b1` | `356cc66516060e4da6bdc53e6f0bbb8e8101673f326b73c68d535eddd04dd7b1` |
| `adb` | 0755 | `1811e253b21b12cbfda7201ebaf86c10e7ddcb5c606a7a81f7c82b4c429c2d3b` | `8f2fa7dbc3f4e09f5610874b419cfaafa8d8bb91cde80a75df2f2325335c8899` |
| `etc1tool` | 0755 | `5f4dae606453a82c696737620ba94f933b49cfce845565c2a1ee3c76f7dbb747` | `982b931bb241208781885fff592ca01f7e9dfa576c26d09c6d3cd389c2333d18` |
| `fastboot` | 0755 | `c97aa28970ba9a46023a8ca52a78dd6547c2c1c4133f9715d4fe551e1dfae152` | `7bd2c5a8c354fd165f939fc4c9fa89f23c8007e0774eafdb4f983cfd410ec618` |
| `hprof-conv` | 0755 | `7be7f34fead2d5a3a4f9e4d88589e20a516427ad1913f341a452498e037c6b04` | `db66301b087bcee63539453b2890c8f3acf5209bbb7a66d3890b9b7b70f5fc26` |
| `lib64/libc++.dylib` | 0755 | `861dfb2d769b81267c118cb061aab1b2637686363a2ecf162411774fa6a37faf` | `aa3d35ce18da14c48a48bc2c5c719347df0ece8fb0f126a807454d28b9c6a729` |
| `make_f2fs` | 0755 | `5a8db8fdd99910931bcdc8ac1184603c05f51efe982a4e3b8940b803a5a60814` | `2a18c3aaddba0672e8371ed8d45aef97f1f146761e0fdba083a7ecd23548c18d` |
| `make_f2fs_casefold` | 0755 | `4dd12ddde8c4758b056442bf3b3541b5e1cf7b6cef19167e7c369de1ed85505c` | `636c97ad8ff6b878f4ecd6f64451465fe6fee7b60613d9e762536befb3c3f0d9` |
| `mke2fs` | 0755 | `29a460f471bdf5cb1c0666bc3ad8e0a1b02788a04e0865a6068aeddc0065afd0` | `62f456116158befefe2e9c82332acb0e51df80fe8227c1f861600aaeda3d47d2` |
| `mke2fs.conf` | 0644 | `ad58a58dcdd24d85055814ca9cac67db89d4e67c434e96774bdce0d0a007d067` | `ad58a58dcdd24d85055814ca9cac67db89d4e67c434e96774bdce0d0a007d067` |
| `source.properties` | 0644 | `2dccd788c0234d8cf7f7457377e57f57527a86a629c6ed54feb8af0f549dac38` | `2dccd788c0234d8cf7f7457377e57f57527a86a629c6ed54feb8af0f549dac38` |
| `sqlite3` | 0755 | `c98030f9ec5cc6c1c193fa8c5bdc156d7404309d63d194a085e655f46819651e` | `7dd4b6715a816073816940da75cf9d30a5a77d1f03fc549cd96892eed57848c7` |

Host-only OS observation: the existing loopback listener's executable pathname
was resolved via proc_pidpath; its dev/inode matched its mapped txt vnode and
the listener PID was checked again. It was **not** the PATH-client inode.
That executable's SHA-256 was
`1f026d5b3eed76725038f1a12bf78503fe871cf73b3d26502f83595056cd243c`.
Google strict all-architectures identity verification succeeded for that image
and the official revised adb; their CodeDirectory hashes **differ** on both
architectures. The listener's containing directory had no source.properties;
its distribution version and complete release tree have not been established.
No packets were sent to the service and no pin was derived from this image.
Needed: independently trace this exact running image to a fixed official
distribution, or coordinate a separately approved deployment (not done here).

Resource authorization is separately unresolved: mode 0600 and the public
decision identify neither an independent issuer nor the original resource.
Both CLI formats stop before any lease/connection until the original resource
authority has an independently verifiable task/device binding unavailable for
caller replacement. Initialization records intent only. A different release
pin cannot close this gate.
