import "./sokoban.ts";
import "./cube.ts";
import "./bridge_lab.ts";
import "./sudoku.ts";
import "./minesweeper.ts";
import "./freecell.ts";
import "./klotski.ts";
import "./tangram.ts";

export {
  createSceneRenderer,
  hasSceneRenderer,
  listRegisteredScenes,
  registerScene,
  type CameraPreset,
  type GameSceneRenderer,
  type SceneRendererFactory,
} from "./registryBase.ts";
