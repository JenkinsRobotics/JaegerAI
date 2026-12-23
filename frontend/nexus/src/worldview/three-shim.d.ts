declare module 'three' {
  // Minimal structural declaration for lazy-loaded offline Three.js globe rendering
  // (avoids adding external @types/three devDependencies).
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const THREE: any;
  export = THREE;
}
