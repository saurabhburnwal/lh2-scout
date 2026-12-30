import { useEffect, useState } from 'react'

export function useRoute() {
  const [route, setRoute] = useState(() => new URLSearchParams(location.search))
  useEffect(() => {
    const sync = () => setRoute(new URLSearchParams(location.search))
    window.addEventListener('popstate', sync)
    return () => window.removeEventListener('popstate', sync)
  }, [])

  const id = route.get('company')
  // Direct row selections are navigable. Previous/next replace the current entry.
  // Close returns to the list even after several different rows were opened.
  function navigate(path: string, replace = false) {
    const depth = history.state?.listDepth ?? 0
    let listDepth = 0
    if (path.startsWith('/?company=')) {
      const fromList = !id || depth > 0
      listDepth = fromList && !replace ? depth + 1 : depth
    }
    history[replace ? 'replaceState' : 'pushState']({ listDepth }, '', path)
    setRoute(new URLSearchParams(location.search))
  }

  return {
    id,
    runs: !id && route.get('view') === 'runs',
    navigate,
    close: () =>
      history.state?.listDepth ? history.go(-history.state.listDepth) : navigate('/', true),
  }
}
