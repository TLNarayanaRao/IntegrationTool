const config = require('../control-plane-desktop/builder.cjs')
module.exports = {...config, win: {...config.win, signtoolOptions: {
  signingHashAlgorithms: ['sha256'], sign: require('./sign-mina-qa.cjs')
}}}
