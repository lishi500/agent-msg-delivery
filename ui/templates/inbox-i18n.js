// Shared UI string lookup. This file is a build input, not a runtime dependency.
const InboxI18n = (() => {
  /* @ts type Dictionary = Record<string, string> */
  /* @ts type LocaleData = { label: string; catalogs: Record<string, Dictionary | undefined> } */
  const data/* @ts : Record<string, LocaleData> */ = /* INBOX LOCALE DATA */ {}
  const owns = (object/* @ts : object */, key/* @ts : string */) =>
    Object.prototype.hasOwnProperty.call(object, key)
  const locales = () => Object.keys(data).map(id => ({ id, label: data[id].label }))
  const ids = Object.keys(data)
  const canonical = (tag/* @ts : string */) => {
    // baseName removes Unicode extensions without stripping script or region.
    try { return new Intl.Locale(tag).baseName.toLowerCase() }
    catch (_) { return '' }
  }
  const fullTag = (tag/* @ts : string */) => {
    try { return new Intl.Locale(tag).toString().toLowerCase() }
    catch (_) { return '' }
  }
  const tags = new Map(ids.map(id => [fullTag(id), id]/* @ts as [string, string] */))
  const resolve = (requested/* @ts : unknown */) => {
    if (typeof requested !== 'string') return 'en'
    const raw = requested.trim().replace(/_/g, '-').toLowerCase()
    const literal = ids.find(id => id.toLowerCase() === raw)
    if (literal) return literal
    const exact = tags.get(fullTag(raw))
    if (exact !== undefined) return exact
    const tag = canonical(raw)
    if (!tag) return 'en'
    const parts = tag.split('-')
    for (let count = parts.length; count > 0; count--) {
      const match = tags.get(parts.slice(0, count).join('-'))
      if (match !== undefined) return match
    }
    // When the sole supported translation of a language is regional (e.g.
    // zh-CN), allow the language-only preference to find it too. Never choose
    // arbitrarily between multiple supported regional translations.
    const family = ids.filter(id => canonical(id).split('-')[0] === parts[0])
    return family.length === 1 ? family[0] : 'en'
  }
  const read = (locale/* @ts : string */, namespace/* @ts : string */) => {
    if (!owns(data, locale)) return undefined
    const catalogs = data[locale].catalogs
    return owns(catalogs, namespace) ? catalogs[namespace] : undefined
  }
  const t = (locale/* @ts : unknown */, key/* @ts : string */,
    params/* @ts : Record<string, string | number> | undefined */ = undefined, namespace = 'common') => {
    const id = resolve(locale)
    const candidates = [read(id, namespace), read(id, 'common'), read('en', namespace), read('en', 'common')]
    const dictionary = candidates.find(entries => entries !== undefined && owns(entries, key))
    const value = dictionary === undefined ? key : dictionary[key]
    if (params == null) return value
    return value.replace(/(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\}(?!\})/g, (match, name) => owns(params, name) ? String(params[name]) : match)
  }
  const catalog = (namespace = 'common') => Object.fromEntries(ids.map(id => [id, {
    ...read('en', 'common'), ...read('en', namespace), ...read(id, 'common'), ...read(id, namespace),
  }]))
  return { locales, resolve, t, catalog }
})()
