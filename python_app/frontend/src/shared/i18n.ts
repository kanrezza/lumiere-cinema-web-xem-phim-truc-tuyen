import english from './messages.en.json'

export function interfaceLanguage(): 'vi' | 'en' {
  const language = typeof document === 'undefined' ? '' : document.documentElement?.lang || ''
  return language.toLowerCase().split('-')[0] === 'en' ? 'en' : 'vi'
}

export function uiLocale(): 'vi-VN' | 'en-GB' {
  return interfaceLanguage() === 'en' ? 'en-GB' : 'vi-VN'
}

const singulars: Record<string, string> = { films: 'film', items: 'item', results: 'result', suggestions: 'suggestion', seconds: 'second', days: 'day', viewers: 'viewer', actors: 'actor', directors: 'director', countries: 'country', genres: 'genre', messages: 'message' }

export function uiNoun(noun: string, count: number): string {
  return interfaceLanguage() === 'en' && count === 1 ? singulars[noun] || noun : noun
}

/** Translate UI labels only; interpolated film titles and user text are untouched. */
export function uiText(message: string, values: Record<string, unknown> = {}): string {
  const dictionary: Record<string, string> = english
  const englishActive = interfaceLanguage() === 'en'
  let pattern = englishActive && Object.prototype.hasOwnProperty.call(dictionary, message)
    ? dictionary[message]! : message
  if (englishActive && pattern === message && message.includes(' / ')) {
    const parts = message.split(' / ')
    if (parts.every(part => Object.prototype.hasOwnProperty.call(dictionary, part))) {
      pattern = parts.map(part => dictionary[part]).join(' / ')
    }
  }
  // Change literal UI nouns before interpolation so user-provided text is never rewritten.
  if (englishActive) {
    pattern = pattern.replace(/\{([a-zA-Z][a-zA-Z0-9_]*)\} ((?:new |search )?)(films|items|results|suggestions|seconds|days|viewers|actors|directors|countries|genres|messages)\b/g,
      (match, key: string, adjective: string, noun: string) =>
        values[key] === 1 || values[key] === '1' ? '{' + key + '} ' + adjective + singulars[noun] : match)
  }
  return pattern.replace(/\{([a-zA-Z][a-zA-Z0-9_]*)\}/g, (token, key: string) =>
    Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : token)
}
