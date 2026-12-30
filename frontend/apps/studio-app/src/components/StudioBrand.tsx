import { BRAND } from '@flowform/site-shell'
import '@flowform/site-shell/header.css'

export function StudioBrand({ compact = false }: { compact?: boolean }) {
  const detail = compact ? 'hidden xl:inline' : 'sidebar-brand__detail'
  return (
    <span className="site-header__brand">
      <span className="site-header__logo" aria-hidden="true">
        <img src={BRAND.logoSrc} alt="" className="site-header__logo-image" />
      </span>
      <span className={`site-header__wordmark ${detail}`}>{BRAND.name}</span>
      <span className={`site-header__badge ${detail}`}>Studio</span>
    </span>
  )
}
