/** Bounded contact shading for close rooms; the large HQ uses direct lighting. */
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { GTAOPass } from 'three/addons/postprocessing/GTAOPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';

class RoomOcclusion extends GTAOPass {
  _overrideVisibility() {
    super._overrideVisibility();
    // Glass and cutout leaves should not become solid occluders in the normal pass.
    this.scene.traverse((object) => {
      if (object.visible && (object.material?.transparent || object.material?.alphaTest > 0)) {
        object.visible = false;
        this._visibilityCache.push(object);
      }
    });
  }
}
export function roomShading(renderer, scene, camera) {
  const composer = new EffectComposer(renderer);
  composer.renderTarget1.samples = composer.renderTarget2.samples = Math.min(4, renderer.capabilities.maxSamples);
  const beauty = new RenderPass(scene, camera);
  const occlusion = new RoomOcclusion(
    scene,
    camera,
    256,
    256,
    undefined,
    { radius: 0.25, thickness: 0.5, distanceFallOff: 1, samples: 8 },
    { samples: 8, radius: 4 },
  );
  occlusion.blendIntensity = 0.9;
  const output = new OutputPass();
  composer.addPass(beauty);
  composer.addPass(occlusion);
  composer.addPass(output);
  return {
    resize(width, height) {
      composer.setSize(width, height);
      // Ambient shading is bounded independently of the screen's pixel density.
      const scale = Math.min(1, 640 / width);
      occlusion.setSize(Math.ceil(width * scale), Math.ceil(height * scale));
    },
    draw() {
      composer.render();
    },
    dispose() {
      beauty.dispose();
      occlusion.dispose();
      // These two materials are omitted by the upstream GTAO dispose method.
      occlusion.gtaoMaterial.dispose();
      occlusion.blendMaterial.dispose();
      output.dispose();
      composer.dispose();
    },
  };
}
