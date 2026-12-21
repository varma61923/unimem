const authentication = require('./authentication');
const { attachAuthHeader, handleApiError } = require('./lib/client');
const newTraceTrigger = require('./triggers/new_trace');
const experimentVerdictTrigger = require('./triggers/experiment_verdict');
const hubEventTrigger = require('./triggers/hub_event');
const newMemoryRecordTrigger = require('./triggers/new_memory_record');
const searches = require('./searches');
const creates = require('./creates');

module.exports = {
  version: require('./package.json').version,
  platformVersion: require('zapier-platform-core').version,

  authentication,

  flags: {
    cleanInputData: false,
  },

  beforeRequest: [attachAuthHeader],
  afterResponse: [handleApiError],

  triggers: {
    [newTraceTrigger.key]: newTraceTrigger,
    [experimentVerdictTrigger.key]: experimentVerdictTrigger,
    [hubEventTrigger.key]: hubEventTrigger,
    [newMemoryRecordTrigger.key]: newMemoryRecordTrigger,
  },

  searches,
  creates,
};
