import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { parse } from 'acorn';

const source = readFileSync(new URL('../src/app.js', import.meta.url), 'utf8');

/**
 * The page's own functions, without a page. app.js reaches for the DOM as soon as it runs, so
 * only its top-level function declarations are evaluated, plus the constants named here.
 */
export function load(...constants) {
  const wanted = new Set(constants);
  const parts = [];
  for (const node of parse(source, { ecmaVersion: 'latest', sourceType: 'script' }).body) {
    if (node.type === 'FunctionDeclaration') parts.push(source.slice(node.start, node.end));
    if (node.type !== 'VariableDeclaration') continue;
    for (const one of node.declarations) {
      if (wanted.delete(one.id.name)) parts.push(`var ${source.slice(one.start, one.end)};`);
    }
  }
  if (wanted.size) throw new Error(`app.js no longer declares ${[...wanted].join(', ')}`);
  const page = vm.createContext({});
  vm.runInContext(parts.join('\n'), page);
  return page;
}
