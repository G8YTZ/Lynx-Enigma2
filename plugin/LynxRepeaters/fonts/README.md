# Bedstead: LynxFax's teletext font

Bedstead is Ben Harris's outline font of the Mullard SAA5050 teletext character generator (the BBC Micro's MODE 7), with glyphs by Ben Harris, Simon Tatham, Marnanel Thurman and Neil Williamson. It is dedicated to the public domain (CC0): https://bjh21.me.uk/bedstead/

- `bedstead-extended.otf`: normal-height characters; 0.75 em wide, so 30 px in LynxFax's 32 x 40 cell at 40 px.
- `bedstead-extra-condensed.otf`: double-height characters; 0.375 em wide, so 30 px wide at 80 px tall.

Built from Bedstead 3.261's source (`tools/bedstead/bedstead.c`) with fontTools:

    gcc -std=c11 -O2 -o bedstead tools/bedstead/bedstead.c
    SOURCE_DATE_EPOCH=1765324800 ./bedstead --extended > e.ttx && ttx -o bedstead-extended.otf e.ttx
    SOURCE_DATE_EPOCH=1765324800 ./bedstead --extra-condensed > c.ttx && ttx -o bedstead-extra-condensed.otf c.ttx
