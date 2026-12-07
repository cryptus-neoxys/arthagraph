# Vendored fonts

These files are checked in so CI never fetches a font over the network.

| File | Family | Weight | Source |
| --- | --- | --- | --- |
| `Inter-Regular.ttf` | Inter | 400 | Google Fonts, SIL Open Font License 1.1 |
| `Inter-Medium.ttf` | Inter | 500 | Google Fonts, SIL Open Font License 1.1 |
| `Inter-SemiBold.ttf` | Inter | 600 | Google Fonts, SIL Open Font License 1.1 |
| `Inter-Bold.ttf` | Inter | 700 | Google Fonts, SIL Open Font License 1.1 |
| `Inter-ExtraBold.ttf` | Inter | 800 | Google Fonts, SIL Open Font License 1.1 |
| `JetBrainsMono-Regular.ttf` | JetBrains Mono | 400 | Google Fonts, SIL Open Font License 1.1 |
| `JetBrainsMono-Medium.ttf` | JetBrains Mono | 500 | Google Fonts, SIL Open Font License 1.1 |
| `JetBrainsMono-Bold.ttf` | JetBrains Mono | 700 | Google Fonts, SIL Open Font License 1.1 |

Inter: https://github.com/rsms/inter  
JetBrains Mono: https://github.com/JetBrains/JetBrainsMono

License texts are in `OFL-Inter.txt` and `OFL-JetBrainsMono.txt`. The exact
byte hashes are in `SHA256SUMS.txt`; `loadFonts()` hashes the same bytes into
the render cache signature, so a font change invalidates every card.
