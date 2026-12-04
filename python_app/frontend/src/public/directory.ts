export interface DirectoryData {
  kind: 'actors' | 'directors' | 'countries' | 'categories'
  title: string
  eyebrow: string
  description: string
  items: { name: string; count: number; href: string; photo?: string | null; bio?: string }[]
  personLabel?: string
  tabs?: { label: string; href: string; active: boolean }[]
  addPersonUrl?: string | null
  query: string
  count: number
  url: string
  catalogUrl: string
  addActorUrl?: string | null
  pagination?: { page: number; pages: number; previous: string | null; next: string | null }
}
