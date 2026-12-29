package io.github.kurumimnm.modelengine.client.engine.vfx;

import com.mojang.blaze3d.vertex.DefaultVertexFormat;
import com.mojang.renderpearl.api.pipeline.BlendFunction;
import com.mojang.renderpearl.api.pipeline.ColorTargetState;
import com.mojang.renderpearl.api.pipeline.CompareOp;
import com.mojang.renderpearl.api.pipeline.DepthStencilState;
import com.mojang.renderpearl.api.pipeline.PrimitiveTopology;
import com.mojang.renderpearl.api.pipeline.RenderPipeline;
import io.github.kurumimnm.modelengine.ModelEngine;
import io.github.kurumimnm.modelengine.engine.vfx.Quads;
import java.util.HashMap;
import java.util.Map;
import net.minecraft.client.renderer.BindGroupLayouts;
import net.minecraft.client.renderer.RenderPipelines;
import net.minecraft.client.renderer.oit.OitPipelineSet;
import net.minecraft.client.renderer.rendertype.RenderSetup;
import net.minecraft.client.renderer.rendertype.RenderType;
import net.minecraft.resources.Identifier;
import net.neoforged.neoforge.client.event.RegisterRenderPipelinesEvent;

/** Light that adds to what is behind it, and coloured glass. Both sides visible, unlit, and never in front of blocks. */
final class VfxRenderTypes {
    private static final Identifier WHITE = id("textures/white.png");
    private static final RenderPipeline.Snippet SNIPPET = RenderPipeline.builder(RenderPipelines.MATRICES_FOG_SNIPPET)
            .withVertexShader(id("core/vfx"))
            .withFragmentShader(id("core/vfx"))
            .withBindGroupLayout(BindGroupLayouts.SAMPLER0)
            .withVertexBinding(0, DefaultVertexFormat.POSITION_TEX_COLOR)
            .withPrimitiveTopology(PrimitiveTopology.QUADS)
            .withDepthStencilState(new DepthStencilState(CompareOp.GREATER_THAN_OR_EQUAL, false))
            .withCull(false)
            .buildSnippet();
    private static final RenderPipeline ADDITIVE = RenderPipeline.builder(SNIPPET).withLocation(id("pipeline/vfx_additive"))
            .withShaderDefine("VFX_ADDITIVE").withColorTargetState(new ColorTargetState(BlendFunction.LIGHTNING)).build();
    private static final RenderPipeline TRANSLUCENT = RenderPipeline.builder(SNIPPET).withLocation(id("pipeline/vfx_translucent"))
            .withColorTargetState(new ColorTargetState(BlendFunction.TRANSLUCENT)).build();
    // the same for the "improved transparency" setting
    private static final OitPipelineSet OIT_ADDITIVE = OitPipelineSet.builder(id("vfx_additive"),
            RenderPipeline.builder(SNIPPET).withShaderDefine("VFX_ADDITIVE").withShaderDefine("OIT_ADDITIVE")).build();
    private static final OitPipelineSet OIT_TRANSLUCENT = OitPipelineSet.builder(id("vfx_translucent"),
            RenderPipeline.builder(SNIPPET)).build();

    private static final Map<Quads.Look, RenderType> TYPES = new HashMap<>();

    private VfxRenderTypes() {
    }

    static void register(RegisterRenderPipelinesEvent e) {
        e.registerPipeline(ADDITIVE);
        e.registerPipeline(TRANSLUCENT);
        e.registerOitPipelineSet(OIT_ADDITIVE);
        e.registerOitPipelineSet(OIT_TRANSLUCENT);
    }

    static RenderType of(Quads.Look look) {
        return TYPES.computeIfAbsent(look, l -> RenderType.create(l.additive() ? "vfx_additive" : "vfx_translucent",
                RenderSetup.builder(l.additive() ? ADDITIVE : TRANSLUCENT)
                        .setOitPipelines(l.additive() ? OIT_ADDITIVE : OIT_TRANSLUCENT)
                        .withTexture("Sampler0", l.texture() == null ? WHITE : Identifier.parse(l.texture()))
                        .sortOnUpload().createRenderSetup()));
    }

    private static Identifier id(String path) {
        return Identifier.fromNamespaceAndPath(ModelEngine.MOD_ID, path);
    }
}
