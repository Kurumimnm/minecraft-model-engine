package io.github.kurumimnm.modelengine.client.engine.viewer;

import java.io.BufferedOutputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Endless GIF89a, written picture by picture so that long recordings need little memory. Every picture has its own
 * 256 colours: exact as long as they suffice, otherwise the closest groups. Written here because AWT, which could do
 * it, does not get along with the game window on every system.
 */
public final class GifWriter implements AutoCloseable {
    private static final int CLEAR = 256;
    private static final int END = 257;

    private final OutputStream out;
    private final int width;
    private final int height;
    private final int delay;

    /** @param delay hundredths of a second between pictures; many programs do not show less than 2 */
    public GifWriter(Path file, int width, int height, int delay) throws IOException {
        if (width < 1 || height < 1 || width > 0xffff || height > 0xffff) {
            throw new IllegalArgumentException("size " + width + "x" + height);
        }
        this.width = width;
        this.height = height;
        this.delay = delay;
        out = new BufferedOutputStream(Files.newOutputStream(file));
        out.write("GIF89a".getBytes(StandardCharsets.US_ASCII));
        u16(width);
        u16(height);
        out.write(new byte[] {0x70, 0, 0, 0x21, (byte) 0xff, 11});
        out.write("NETSCAPE2.0".getBytes(StandardCharsets.US_ASCII));
        out.write(new byte[] {3, 1, 0, 0, 0});
    }

    /** Pixels as RGB row by row; anything above the lowest 24 bits is ignored. */
    public void frame(int[] rgb) throws IOException {
        if (rgb.length != width * height) {
            throw new IllegalArgumentException("wrong size");
        }
        byte[] indices = new byte[rgb.length];
        int[] palette = quantize(rgb, indices);
        out.write(new byte[] {0x21, (byte) 0xf9, 4, 4});
        u16(delay);
        out.write(new byte[] {0, 0, 0x2c, 0, 0, 0, 0});
        u16(width);
        u16(height);
        out.write(0x87);
        for (int i = 0; i < 256; i++) {
            int c = i < palette.length ? palette[i] : 0;
            out.write(c >> 16);
            out.write(c >> 8);
            out.write(c);
        }
        out.write(8);
        byte[] data = compress(indices);
        for (int i = 0; i < data.length; i += 255) {
            int n = Math.min(255, data.length - i);
            out.write(n);
            out.write(data, i, n);
        }
        out.write(0);
    }

    @Override
    public void close() throws IOException {
        try (out) {
            out.write(0x3b);
        }
    }

    private void u16(int v) throws IOException {
        out.write(v);
        out.write(v >> 8);
    }

    /** One colour of the picture, how often it occurs and the place in the palette that it gets. */
    private static final class Shade {
        final int rgb;
        int count;
        int index;

        Shade(int rgb) {
            this.rgb = rgb;
        }

        int channel(int c) {
            return rgb >> 16 - 8 * c & 255;
        }
    }

    private record Group(List<Shade> shades, int channel, double weight) {
        static Group of(List<Shade> shades) {
            int channel = 0;
            int range = -1;
            long count = 0;
            for (int c = 0; c < 3; c++) {
                int lo = 255;
                int hi = 0;
                for (Shade s : shades) {
                    lo = Math.min(lo, s.channel(c));
                    hi = Math.max(hi, s.channel(c));
                }
                if (hi - lo > range) {
                    range = hi - lo;
                    channel = c;
                }
            }
            for (Shade s : shades) {
                count += s.count;
            }
            return new Group(shades, channel, range * Math.sqrt(count));
        }
    }

    /** Median cut over the colours that really occur. */
    private static int[] quantize(int[] rgb, byte[] indices) {
        Map<Integer, Shade> all = new HashMap<>();
        Shade[] of = new Shade[rgb.length];
        Shade last = null;
        for (int i = 0; i < rgb.length; i++) {
            int c = rgb[i] & 0xffffff;
            if (last == null || last.rgb != c) {
                last = all.computeIfAbsent(c, Shade::new);
            }
            last.count++;
            of[i] = last;
        }
        List<Group> groups = new ArrayList<>();
        if (all.size() <= 256) {
            all.values().forEach(s -> groups.add(new Group(List.of(s), 0, 0)));
        } else {
            groups.add(Group.of(new ArrayList<>(all.values())));
            while (groups.size() < 256) {
                int best = 0;
                for (int i = 1; i < groups.size(); i++) {
                    if (groups.get(i).weight > groups.get(best).weight) {
                        best = i;
                    }
                }
                Group g = groups.remove(best);
                List<Shade> s = g.shades;
                s.sort((a, b) -> Integer.compare(a.channel(g.channel), b.channel(g.channel)));
                long half = 0;
                for (Shade x : s) {
                    half += x.count;
                }
                half /= 2;
                int cut = 1;
                for (long sum = s.getFirst().count; cut < s.size() - 1 && sum + s.get(cut).count <= half; cut++) {
                    sum += s.get(cut).count;
                }
                groups.add(Group.of(new ArrayList<>(s.subList(0, cut))));
                groups.add(Group.of(new ArrayList<>(s.subList(cut, s.size()))));
            }
        }
        int[] palette = new int[groups.size()];
        for (int i = 0; i < palette.length; i++) {
            long n = 0;
            long[] sum = new long[3];
            for (Shade s : groups.get(i).shades) {
                s.index = i;
                n += s.count;
                for (int c = 0; c < 3; c++) {
                    sum[c] += (long) s.channel(c) * s.count;
                }
            }
            palette[i] = (int) ((sum[0] + n / 2) / n << 16 | (sum[1] + n / 2) / n << 8 | (sum[2] + n / 2) / n);
        }
        for (int i = 0; i < of.length; i++) {
            indices[i] = (byte) of[i].index;
        }
        return palette;
    }

    private static byte[] compress(byte[] in) {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream(in.length / 4 + 16);
        // open addressing: prefix << 8 | next symbol, and the code of that string
        int[] keys = new int[1 << 14];
        int[] codes = new int[1 << 14];
        Arrays.fill(keys, -1);
        int[] bits = {0, 0};
        int size = 9;
        int next = END + 1;
        put(bytes, bits, CLEAR, size);
        int prefix = in[0] & 255;
        for (int i = 1; i < in.length; i++) {
            int key = prefix << 8 | in[i] & 255;
            int at = key * 0x9E3779B1 >>> 18;
            while (keys[at] != -1 && keys[at] != key) {
                at = at + 1 & keys.length - 1;
            }
            if (keys[at] == key) {
                prefix = codes[at];
                continue;
            }
            put(bytes, bits, prefix, size);
            prefix = in[i] & 255;
            if (next == 4096) {
                put(bytes, bits, CLEAR, size);
                Arrays.fill(keys, -1);
                size = 9;
                next = END + 1;
            } else {
                keys[at] = key;
                codes[at] = next;
                if (next++ == 1 << size) {
                    size++;
                }
            }
        }
        put(bytes, bits, prefix, size);
        if (next == 1 << size && size < 12) {
            size++;
        }
        put(bytes, bits, END, size);
        if (bits[1] > 0) {
            bytes.write(bits[0]);
        }
        return bytes.toByteArray();
    }

    /** {@code bits}: what is waiting, and how much of it. */
    private static void put(ByteArrayOutputStream out, int[] bits, int code, int size) {
        bits[0] |= code << bits[1];
        bits[1] += size;
        while (bits[1] >= 8) {
            out.write(bits[0]);
            bits[0] >>>= 8;
            bits[1] -= 8;
        }
    }
}
