// La scène est partagée par les détections, le plan et le journal.
export const state = { scene: null };

export function findObject(id) {
  return state.scene?.objects.find((object) => object.id === id);
}

export function findPlatform(id) {
  return state.scene?.platforms.find((platform) => platform.id === id);
}
