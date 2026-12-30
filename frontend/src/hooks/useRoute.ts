import { useEffect, useState } from 'react'

export function useRoute() {
  const [route, setRoute] = useState(() => new URLSearchParams(location.search))
  useEffect(() => {
    const sync = () => setRoute(new URLSearchParams(location.search))
    window.addEventListener('popstate', sync)
    return () => window.removeEventListener('popstate', sync)
  }, [])

  function navigate(path: string, replace = false) {
    const drawer = path.startsWith('/?company=')
    const previous = replace ? history.state?.fromList : true
    history[replace ? 'replaceState' : 'pushState']({ fromList: drawer && previous }, '', path)
    setRoute(new URLSearchParams(location.search))
  }

  return {
    id: route.get('company'),
    runs: route.get('view') === 'runs',
    navigate,
    close: () => (history.state?.fromList ? history.back() : navigate('/', true)),
  }
}
