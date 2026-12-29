package io.github.kurumimnm.modelengine.client.engine.viewer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.awt.image.BufferedImage;
import java.nio.file.Path;
import java.util.Random;
import javax.imageio.ImageIO;
import javax.imageio.ImageReader;
import javax.imageio.stream.ImageInputStream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class GifWriterTest {
    @TempDir
    Path folder;

    @Test
    void anotherProgramReadsBackTheSamePictures() throws Exception {
        int w = 211;
        int h = 97;
        Random random = new Random(1);
        int[] colors = random.ints(256, 0, 1 << 24).toArray();
        int[][] frames = new int[4][w * h];
        for (int i = 0; i < w * h; i++) {
            frames[0][i] = colors[random.nextInt(256)];                     // fills the code table more than once
            frames[1][i] = 0x123456;
            frames[2][i] = colors[i / w / 7 * 5 + i % w / 40];
            frames[3][i] = (i % w) << 16 | (i / w * 2) << 8 | (i * 31 & 127);   // more colours than fit
        }
        Path file = folder.resolve("a.gif");
        try (GifWriter g = new GifWriter(file, w, h, 4)) {
            for (int[] f : frames) {
                g.frame(f);
            }
        }
        ImageReader reader = ImageIO.getImageReadersByFormatName("gif").next();
        try (ImageInputStream in = ImageIO.createImageInputStream(file.toFile())) {
            reader.setInput(in);
            assertEquals(4, reader.getNumImages(true));
            for (int f = 0; f < 4; f++) {
                BufferedImage image = reader.read(f);
                long error = 0;
                for (int i = 0; i < w * h; i++) {
                    int c = image.getRGB(i % w, i / w) & 0xffffff;
                    if (f < 3) {
                        assertEquals(frames[f][i], c);
                    }
                    for (int s = 0; s < 24; s += 8) {
                        error += Math.abs((c >> s & 255) - (frames[f][i] >> s & 255));
                    }
                }
                assertTrue(error / (3.0 * w * h) < 10, "mean error " + error / (3.0 * w * h));
            }
        }
    }

    @Test
    void everyLengthEndsCleanly() throws Exception {
        // the code size changes at certain lengths; the end mark must follow it
        ImageReader reader = ImageIO.getImageReadersByFormatName("gif").next();
        Random random = new Random(2);
        for (int n = 1; n < 1200; n++) {
            int[] rgb = random.ints(n, 0, 200).toArray();
            Path file = folder.resolve("b.gif");
            try (GifWriter g = new GifWriter(file, n, 1, 2)) {
                g.frame(rgb);
            }
            try (ImageInputStream in = ImageIO.createImageInputStream(file.toFile())) {
                reader.setInput(in);
                BufferedImage image = reader.read(0);
                for (int i = 0; i < n; i++) {
                    assertEquals(rgb[i], image.getRGB(i, 0) & 0xffffff);
                }
            }
        }
    }
}
