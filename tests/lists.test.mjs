// Checks the medicine lists and the matching rules of the page.
// Run: node --test tests/*.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const file = (p) => readFileSync(new URL('../docs/' + p, import.meta.url));
const src = file('app.js').toString();
const part = (from, to) => {
  const a = src.indexOf(from), b = src.indexOf(to, a);
  assert.ok(a >= 0 && b > a, `app.js no longer has "${from}" before "${to}"`);
  return src.slice(a, b);
};
// The page's own code, without the parts that need a browser.
const page = vm.createContext({});
vm.runInContext(`var pick = "IN", byKey = {};
${part('var ALIAS', 'function country(')}
${part('function expand(d)', 'var hashes')}
${part('var wordLists', '// Shown when a data file')}`, page);

const manifest = JSON.parse(file('data/manifest.json')).files;
const codes = ['IN', 'US', 'CA', 'EU'], lists = {};
for (const c of codes) {
  lists[c] = page.expand(JSON.parse(file(`data/${c}.json`)));
  for (const p of lists[c]) {
    page.addKeys(p);
    p.nb = page.norm(p.b);
    p.ns = p.s.map((s) => `${page.norm(s[0])} ${page.inn(s[0])}`).join(' ');
  }
}
const find = (c, brand, form) => {
  const hit = lists[c].find((p) => p.b.toLowerCase() === brand.toLowerCase() && (!form || p.f.includes(form)));
  assert.ok(hit, `${brand} is missing from ${c}`);
  return hit;
};

test('every list matches its fingerprint in the manifest', () => {
  for (const name of Object.keys(manifest)) {
    assert.equal(createHash('sha256').update(file('data/' + name)).digest('hex'), manifest[name], name);
  }
});

test('the lists are whole and have no broken letters', () => {
  assert.ok(codes.reduce((n, c) => n + lists[c].length, 0) > 160000);
  for (const c of codes) for (const p of lists[c]) {
    assert.ok(p.b && p.s.length && p.s.every((s) => s[0]), `${c}: ${JSON.stringify(p)}`);
    assert.doesNotMatch(p.b + p.f + p.m, /Ã.|Â.|�/, `${c}: ${p.b}`);
  }
});

test('forms go to the right type', () => {
  const cases = {
    'oral tablet': 'oral', 'film-coated oral tablet': 'oral', capsule: 'oral', 'orodispersible tablet': 'oral',
    'prolonged-release oral tablet': 'slow', 'gastro-resistant oral capsule': 'gastro',
    'oral suspension': 'liquid', 'oral syrup': 'liquid', 'solution for infusion': 'injection',
    'powder for solution for injection': 'injection', 'cutaneous cream': 'skin', '': 'none',
    solution: 'fluid', 'eye drops': 'eye', mouthwash: 'mouth', 'injection, suspension, extended release': 'depot',
  };
  for (const [form, kind] of Object.entries(cases)) assert.equal(page.kindOf(form), kind, form);
});

test('a type is known for nearly every medicine that has a form', () => {
  for (const c of codes) {
    const other = lists[c].filter((p) => p.kind === 'other').length / lists[c].length;
    assert.ok(other < 0.08, `${c}: ${(other * 100).toFixed(1)}% have no type`);
  }
});

test('the same salts in another type are not treated as the same medicine', () => {
  const tablet = find('IN', 'Pan', 'gastro-resistant'), injection = find('IN', 'Pan', 'injection');
  assert.notEqual(tablet.kind, injection.kind);
  assert.notEqual(tablet.fk, injection.fk);
});

test('close spellings are offered', () => {
  for (const [typed, want] of [['paracetmol', 'Paracetamol'], ['crosin', 'Crocin'], ['azithromicin', 'Azithromycin']]) {
    assert.ok(page.suggest([typed], lists.IN).includes(want), typed);
  }
  assert.equal(page.suggest(['zzzzqq'], lists.IN).length, 0);
});
