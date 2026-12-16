const config = require('../package.json').build
module.exports = {...config, win: {...config.win, signtoolOptions: {
  signingHashAlgorithms: ['sha256'], sign: require('./sign-mina-qa.cjs')
}}}
