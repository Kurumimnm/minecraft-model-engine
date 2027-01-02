package io.github.kurumimnm.modelengine.engine.animation;

import static org.junit.jupiter.api.Assertions.*;

import com.google.gson.JsonParser;
import io.github.kurumimnm.modelengine.engine.model.ModelDefinition;
import io.github.kurumimnm.modelengine.engine.model.ModelParser;
import io.github.kurumimnm.modelengine.engine.model.Pose;
import java.nio.file.Files;
import java.nio.file.Path;
import org.joml.Vector3f;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

class ReachTest {
    private static ModelDefinition model;

    @BeforeAll
    static void load() throws Exception {
        model = ModelParser.parse(JsonParser.parseString(Files.readString(Path.of("src/testmod/resources/assets/example/model_engine/walker/model.json"))));
    }

    private static Vector3f forward(Pose p, String bone) {
        return p.matrix(model.boneIndex(bone)).transformDirection(new Vector3f(0, 0, -1)).normalize();
    }

    @Test
    void aNeckTurnsToTheRightAndDownAsTheGameCounts() {
        Pose p = new Pose(model);
        int[] neck = {model.boneIndex("mast"), model.boneIndex("bulb")};
        Reach.look(p, neck, 90, 0);
        // the model looks along -Z, so its right is +X
        assertEquals(0, forward(p, "bulb").distance(1, 0, 0), 1e-4);
        assertEquals(0, forward(p, "mast").distance((float) Math.sqrt(0.5), 0, (float) -Math.sqrt(0.5)), 1e-4);

        p = new Pose(model);
        p.rotation[0].rotateZ(0.2f);          // whatever the clip does with the body
        p.update();
        Vector3f before = forward(p, "bulb");
        Reach.look(p, neck, 0, 30);
        assertEquals(30, Math.toDegrees(Math.asin(before.y) - Math.asin(forward(p, "bulb").y)), 2);
        assertEquals(0, forward(p, "tail_1").distance(p.matrix(0).transformDirection(new Vector3f(0, 0, -1))), 1e-4);
    }

    @Test
    void aFootIsLiftedByBendingTheLegOnly() {
        for (float height : new float[] {0.1f, 0.5f, -0.02f}) {
            Pose p = new Pose(model);
            p.rotation[model.boneIndex("thigh_front_l")].rotateX(0.3f);
            p.rotation[model.boneIndex("shin_front_l")].rotateX(-0.5f);
            p.update();
            int upper = model.boneIndex("thigh_front_l");
            int lower = model.boneIndex("shin_front_l");
            Reach.Leg leg = new Reach.Leg(model, upper, lower, -1, new float[] {0.62f, 0, -0.8f});
            Vector3f was = leg.tip(p);
            Vector3f hip = p.matrix(upper).getTranslation(new Vector3f());
            float shin = p.matrix(lower).getTranslation(new Vector3f()).distance(was);
            leg.lift(p, height);
            assertEquals(0, leg.tip(p).distance(was.x, was.y + height, was.z), 1e-3, "lifted by " + height);
            assertEquals(0, p.matrix(upper).getTranslation(new Vector3f()).distance(hip), 1e-6);
            assertEquals(shin, p.matrix(lower).getTranslation(new Vector3f()).distance(leg.tip(p)), 1e-4);
        }
    }

    @Test
    void aFootKeepsItsDirectionAndALegNoLongerThanItIs() {
        Pose p = new Pose(model);
        // the last two parts of the tail as shin and foot; what counts are three bones in a row
        int a = model.boneIndex("tail_1");
        int b = model.boneIndex("tail_2");
        int c = model.boneIndex("tail_3");
        p.rotation[b].rotateX(0.6f);
        p.update();
        Reach.Leg leg = new Reach.Leg(model, a, b, c, new float[] {0, 1.7f, 2.3f});
        Vector3f foot = forward(p, "tail_3");
        Vector3f was = leg.tip(p);
        leg.lift(p, 0.2f);
        assertEquals(0, forward(p, "tail_3").distance(foot), 1e-4);
        assertEquals(was.y + 0.2f, leg.tip(p).y, 1e-3);
        leg.lift(p, -50);
        assertTrue(leg.tip(p).y > was.y - 3 && Float.isFinite(leg.tip(p).y));
    }
}
