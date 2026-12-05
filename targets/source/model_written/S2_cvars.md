# Registry of named configuration variables

A program keeps configuration variables in a central registry. Each variable registers itself by name when the program starts, before `main` runs, from the translation unit that defines it. A small embedded command script then reads and changes them.

## Registration

- Variables are defined in at least three different `.cpp` files: the `audio.` variables in one, the `video.` variables in another, the `net.` variables in a third. Each registers itself through a static object whose constructor adds it to the registry. The registry must be safe against the unspecified order of static initialisation across translation units.
- Each variable has: a name, a type, a default value, and a help text. Types: integer (with inclusive minimum and maximum), boolean, text (with maximum length in characters), choice (one of a fixed list of words).
- The registry can look a variable up by exact name and by the FNV-1a 32-bit hash of the name's bytes.

## The variables

| Name | Type | Default | Constraint | Help text |
|---|---|---|---|---|
| audio.volume | integer | 80 | 0..100 | Master volume |
| audio.muted | boolean | false | | Mute all sound |
| audio.device | text | default | max 16 | Output device |
| audio.rate | choice | 48000 | 22050, 44100, 48000, 96000 | Sample rate |
| video.width | integer | 1280 | 320..7680 | Window width |
| video.height | integer | 720 | 200..4320 | Window height |
| video.vsync | boolean | true | | Wait for vertical sync |
| video.mode | choice | windowed | windowed, borderless, fullscreen | Display mode |
| video.title | text | Untitled | max 24 | Window title |
| net.port | integer | 3979 | 1024..65535 | Listen port |
| net.public | boolean | false | | Advertise server |
| net.name | text | server | max 20 | Server name |
| net.timeout | integer | 30 | 5..600 | Seconds before disconnect |
| net.protocol | choice | tcp | tcp, udp | Transport |

## Value syntax

- integer: optional `-`, then decimal digits only; must lie within the constraint.
- boolean: exactly `true`, `false`, `on`, `off`, `1`, `0` (on and 1 mean true). Printed as `true` / `false`.
- text: the rest of the command line after the name and one space, taken verbatim (may contain spaces); must not be longer than the maximum and must not be empty.
- choice: must be exactly one of the listed words.

## Commands

The script is these lines, executed in order (the command is the first word):

```
get audio.volume
set audio.volume 65
set audio.volume 101
set audio.volume 5x
get audio.volume
toggle audio.muted
toggle audio.muted
toggle video.width
set video.mode fullscreen
set video.mode tiled
set video.title Orbital Garden
set video.title This title is much too long for it
set net.name lobby one
reset audio.volume
get audio.volume
get net.missing
set net.port 1023
set net.port 27015
set net.public on
set video.vsync 0
hash 82d3522d
hash 1b6a2d41
list video.
list net.
list audio.rate
count
```

Behaviour and output, one or more `RESULT` lines per command:

- `get <name>` → `RESULT get <name> = <value>`
- `set <name> <value>` → on success `RESULT set <name> = <new value>`; if the value is invalid or out of range, the variable is unchanged and the line is `RESULT set <name> rejected`
- `toggle <name>` → for a boolean, flips it: `RESULT toggle <name> = <new value>`; for any other type: `RESULT toggle <name> rejected`
- `reset <name>` → restores the default: `RESULT reset <name> = <value>`
- `hash <8 hex digits>` → looks the variable up by the hash of its name: `RESULT hash <hex> = <name>`, or `RESULT hash <hex> none` if no variable has that hash
- `list <prefix>` → every variable whose name starts with the prefix, in ascending byte order of name, one line each: `RESULT list <name> <type> <value> changed=<yes|no>` where `<type>` is `int`, `bool`, `text` or `choice`, and `changed` says whether the current value differs from the default. If none match, nothing is printed.
- `count` → `RESULT count total=<number of variables> changed=<number whose value differs from its default>`
- A name that is not registered, for any command: `RESULT <command> <name> unknown`

After the script, print one line with the FNV-1a hash of all current values: concatenate, in ascending byte order of name, `<name>=<value>\n` for every variable, and print `RESULT digest <8 hex digits>`.

Also at start-up, before the script, print `RESULT registered <number of variables>`.
