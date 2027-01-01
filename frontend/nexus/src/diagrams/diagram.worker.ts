import { diagramImage } from './render.ts';

self.onmessage = async ({data}) => {
  try {
    self.postMessage(await diagramImage(data.source, data.dark));
  } catch (error) {
    const message = error instanceof Error ? error.message : '';
    self.postMessage({error: /^(Unsupported diagram|Diagram exceeds)/.test(message)
      ? message : 'Could not render this diagram. Check the source.'});
  }
};
