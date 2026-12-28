import { metadataLabel, metadataValue } from './metadataLocalization'

export function SourceMetadata({ metadata }: { metadata: Record<string, string> }) {
  if (!Object.keys(metadata).length) return null
  return <details>
    <summary>Метаданные исходного файла</summary>
    <dl className="source-metadata">{Object.entries(metadata).map(([key, value]) =>
      <div key={key}><dt>{metadataLabel(key)}</dt><dd>{metadataValue(key, value)}</dd></div>)}</dl>
  </details>
}
