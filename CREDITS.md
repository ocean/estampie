# Credits

Felucca is Leo Kuroshita's ([@kurogedelic](https://github.com/kurogedelic), [Hügelton Instruments](https://hugelton.com)). It uses and
thanks the work below; each keeps its own licence (see [LICENSE](LICENSE), [LICENSING.md](LICENSING.md) and [LICENSES/](LICENSES/)).

- **[Hügelton Instruments](https://hugelton.com)** (Leo Kuroshita, [@kurogedelic](https://github.com/kurogedelic)):
  Felucca itself; the PHASE engine; the DRUM voices and kits; the Hügelton Sample
  Pack (the drum samples, CC0 1.0); the [Fukiai](https://github.com/hugelton/Fukiai) icon
  font ([MIT](LICENSES/MIT-Fukiai.txt)); the ANALOG, LOFI, TRIO, WHEEL and NOISE engines
  ([Felucca-Engines](https://github.com/hugelton/Felucca-Engines), [MIT](LICENSES/MIT-Felucca-Engines.txt))
- Fonts: [Inter Tight](https://github.com/rsms/inter-tight) by The Inter Project Authors, [SIL OFL 1.1](LICENSES/OFL-InterTight.txt);
  the browser emulator's labels: [DotGothic16](https://github.com/fontworks-fonts/DotGothic16) by The DotGothic16 Project Authors, [SIL OFL 1.1](LICENSES/OFL-DotGothic16.txt)
- Samples: [Versilian Studios](https://versilian-studios.com/) [VSCO-2 Community Edition](https://github.com/sgossner/VSCO-2-CE) and [VCSL](https://github.com/sgossner/VCSL), CC0 1.0: the SAMPLE sets, also SLICE's PIANO and PIANO HD ([attribution](assets/samples-cc0/ATTRIBUTION.txt))
- VOICE engine: after [klattsch](https://github.com/tgies/klattsch) by Tony Gies (MIT); formant data from Klatt (1980) and Hillenbrand et al. (1995)
- PHYS engine: models ported from [DaisySP](https://github.com/electro-smith/DaisySP) by Electrosmith and Emilie Gillet ([MIT](LICENSES/MIT-DaisySP.txt)) and from Emilie Gillet's [eurorack](https://github.com/pichenettes/eurorack) code ([MIT](LICENSES/MIT-Rings.txt))
- FM6 engine: msfa from [Dexed](https://github.com/asb2m10/dexed) by Google Inc. and Pascal Gauthier ([Apache-2.0](LICENSES/Apache-2.0-msfa.txt))
- Second core: its start, mailbox and guards from [X0X](https://github.com/charlesvestal/fm1-x0x) by [charlesvestal](https://github.com/charlesvestal)
  with the dual-core findings of [Melodee](https://github.com/keremimo/melodee) by [keremimo](https://github.com/keremimo); its audio split,
  measurements and hardening after [Jangada](https://github.com/zednaked/jangada) by [zednaked](https://github.com/zednaked) (all GPL-3.0)
- KEY TOUCH (velocity and aftertouch from the FM-1's own keys): the measuring trick, the sensing and the pressure from
  [Velo](https://github.com/charlesvestal/fm1-velocity) and [MONK-1](https://github.com/charlesvestal/fm1-monk) by
  [charlesvestal](https://github.com/charlesvestal) (GPL-3.0), ported to integer arithmetic and ESTAMPIE's keyboard
- Screen reader: [fm1-reader](https://github.com/charlesvestal/fm1-reader) by
  [charlesvestal](https://github.com/charlesvestal) (MIT; its voice, eSpeak NG, GPL-3.0-or-later): the protocol, the
  words-file format, the audit and the reader page; ESTAMPIE's `ui_speak.c` says what its own screen shows
- Browser emulator: after [X0X](https://github.com/charlesvestal/fm1-x0x) by [charlesvestal](https://github.com/charlesvestal) (GPL-3.0), a Felucca fork whose browser build showed the way
- USB update: the boot-area check that lets V15 install over any bootloader the FM-1 can start, and m-bootloader's
  installer be taken, from
  [felucca-bsp](https://github.com/hugelton/felucca-bsp) `afd83ed` by [charlesvestal](https://github.com/charlesvestal) (MPL-2.0)
- The ESTAMPIE scene's dance, *La Quinte Estampie Real* (Paris, BnF fr. 844, c. 1300): transcribed from Pierre Aubry's
  edition, *Estampies et danses royales* (Paris, 1907; public domain, [Internet Archive](https://archive.org/details/estampiesetdans01aubrgoog)),
  its puncta I and II checked against [Andy Hornby](http://www.andyhornby.net/)'s ABC
- The compiler: [pi32v2-llvm](https://github.com/jvitkauskas/pi32v2-llvm) by [jvitkauskas](https://github.com/jvitkauskas)
  (Julius Vitkauskas; LLVM's licence, Apache-2.0 with LLVM exceptions), the open clang and ld.lld for the FM-1's CPU,
  run from [fm1-firmware-build-image](https://github.com/ocean/fm1-firmware-build-image); llvm-objdump's text read as
  JieLi's with `open_dis` from [fm1-base](https://github.com/charlesvestal/fm1-base) by
  [charlesvestal](https://github.com/charlesvestal) (MPL-2.0, `tools/open_dis.py`)
- Package format and boot files: [JieLi AC79 SDK](https://gitee.com/Jieli-Tech/fw-AC79_AIoT_SDK) ([Apache-2.0](LICENSES/Apache-2.0.txt); three of its files are in every package, none in this tree)
- Contributions: [keremimo](https://github.com/keremimo) (white-key scales, #2), [ChanceTheMaker](https://github.com/ChanceTheMaker)
  (TRS MIDI, bend, sustain and clock, palettes, favourites, editor display settings: #8, #10, #11, #12),
  [andreahaku](https://github.com/andreahaku) (sample recording and trim, #29; SLICE manual slices and tests, #27, #22),
  [spinkham](https://github.com/spinkham) (the boot fix for 0.9 projects, #111; the emulator's MIDI knobs, #182),
  [ugai](https://github.com/ugai) (the Try page's horizontal knob drag, #240),
  [zednaked](https://github.com/zednaked) (ratchets, #100),
  [jasonpersinger](https://github.com/jasonpersinger) (the ROOM reverb click fix, #121),
  [renebohne](https://github.com/renebohne) (MIDI Program Change, #179),
  [gospodindilly-ops](https://github.com/gospodindilly-ops) (the second core, #247)
