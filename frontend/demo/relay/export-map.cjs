const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')

const demo = path.resolve(__dirname, '..')
const html = fs.readFileSync(path.join(demo, 'Relay-map.html'), 'utf8')
const loader = "function screenshot(id){return 'relay-shots/'+id+'.png'}"
if (!html.includes(loader)) throw Error('Проверьте загрузку изображений в Relay-map.html')

const dir = path.join(demo, 'relay-shots')
const images = {}
for (const name of fs.readdirSync(dir).sort()) {
  if (!/^[\w-]+\.png$/.test(name)) continue
  images[path.basename(name, '.png')] = 'data:image/png;base64,' + fs.readFileSync(path.join(dir, name), 'base64')
}
if (!Object.keys(images).length) throw Error('В relay-shots нет снимков')

const output = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'relay-')), 'Relay-map.html')
const inline = 'const images=' + JSON.stringify(images) + '\nfunction screenshot(id){return images[id]}'
fs.writeFileSync(output, html.replace(loader, () => inline))
console.log(output)
