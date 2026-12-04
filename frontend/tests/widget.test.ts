import { describe, expect, it } from 'vitest';

import { scopeCss } from '@/widget/scopeCss';
import { parseRoute } from '@/widget/WidgetApp';

describe('<agentworks-app> routes', () => {
  it('maps console paths to screens', () => {
    expect(parseRoute('/')).toEqual({ kind: 'list' });
    expect(parseRoute('/workflows')).toEqual({ kind: 'list' });
    expect(parseRoute('/workflows/new')).toEqual({ kind: 'editor', id: null });
    expect(parseRoute('/workflows/wf_1')).toEqual({ kind: 'editor', id: 'wf_1' });
    expect(parseRoute('/workflows/wf_1/')).toEqual({ kind: 'editor', id: 'wf_1' });
    expect(parseRoute('/somewhere/else')).toEqual({ kind: 'list' });
  });
});

describe('<agentworks-app> stylesheet', () => {
  it('moves page-level rules onto the host and the theme element', () => {
    const css = ":root{--a:1}:root[data-theme='light']{--a:2}html,body{height:100%}body{margin:0}.tbody,.body-x{x:1}";
    expect(scopeCss(css)).toBe(
      ':host{--a:1}.aw-theme[data-theme="light"]{--a:2}html,.aw-theme{height:100%}.aw-theme{margin:0}.tbody,.body-x{x:1}',
    );
    expect(scopeCss(':root[data-theme=light]{--a:2}')).toBe('.aw-theme[data-theme="light"]{--a:2}');
  });
});
