import { registerHooks } from 'node:module';
import { fileURLToPath } from 'node:url';
import { transformSync } from '@babel/core';
import stylexPlugin from '@stylexjs/babel-plugin';

// Compile the real styles in Node tests, just as Vite does for the application.
const frontendRoot = fileURLToPath(new URL('../../', import.meta.url));
registerHooks({
  load(url, context, nextLoad) {
    const moduleSource = nextLoad(url, context);
    if (!url.startsWith('file:') || url.includes('/node_modules/') || !/\.[cm]?[jt]sx?$/.test(url)) return moduleSource;
    const source = moduleSource.source?.toString();
    if (!source?.includes('@stylexjs/stylex')) return moduleSource;
    const compilation = transformSync(source, {
      filename: fileURLToPath(url),
      babelrc: false,
      configFile: false,
      sourceMaps: 'inline',
      parserOpts: { plugins: ['typescript', 'jsx'] },
      plugins: [[stylexPlugin, {
        dev: false,
        runtimeInjection: false,
        unstable_moduleResolution: { type: 'commonJS', rootDir: frontendRoot },
      }]],
    });
    return { ...moduleSource, source: compilation.code };
  },
});
