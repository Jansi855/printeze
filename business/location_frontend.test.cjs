const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(require('node:path').join(__dirname, '../static/js/location.js'), 'utf8');

function setup(result = {success:true, location:{city:'Detected city', address:'Detected road'}}) {
  let click, success, failure, requests = 0;
  const elements = Object.fromEntries(['address','locality','city','district','state','pin_code','country','latitude','longitude','csrfmiddlewaretoken'].map(name => [name,{value:''}]));
  elements.csrfmiddlewaretoken.value = 'test-token';
  const button = {hidden:true, addEventListener:(event, callback) => {click=callback;}};
  const status = {textContent:''}, coordinates = {textContent:''};
  const section = {dataset:{locationEndpoint:'/api/location/reverse/'}, closest:()=>({elements})};
  const context = {
    document:{querySelector:()=>section, getElementById:id=>({'detect-location':button,'location-status':status,'location-coordinates':coordinates}[id]), addEventListener:(event, callback)=>callback()},
    window:{isSecureContext:true}, navigator:{geolocation:{getCurrentPosition:(ok, error, options)=>{requests++;success=ok;failure=error;assert.equal(options.timeout,10000);}}},
    fetch:async(url,options)=>{assert.equal(options.headers['X-CSRFToken'],'test-token');return {ok:result.success,json:async()=>result};},
    AbortController, setTimeout, clearTimeout, console
  };
  vm.runInNewContext(source, context);
  return {elements,button,status,click:()=>click(),success:()=>success({coords:{latitude:28,longitude:77,accuracy:20}}),failure:code=>failure({code}),requests:()=>requests};
}

test('location requested only on click, normalized fields editable, coordinates retained', async()=>{
  const ui=setup(); assert.equal(ui.requests(),0); ui.click();assert.equal(ui.button.disabled,true);
  await ui.success(); assert.equal(ui.elements.city.value,'Detected city');assert.equal(ui.elements.latitude.value,'28.000000');
  ui.elements.city.value='Corrected city';assert.equal(ui.elements.latitude.value,'28.000000');assert.equal(ui.button.disabled,false);
  assert.match(ui.status.textContent,/Location found/);
});
test('denied, unavailable and timed out locations leave manual entry usable',()=>{
  for(const [code,message] of [[1,/Enter the address manually/],[2,/Enter the address manually/],[3,/Enter the address manually/]]) {
    const ui=setup();ui.elements.city.value='Manual city';ui.click();ui.failure(code);
    assert.match(ui.status.textContent,message);assert.equal(ui.elements.city.value,'Manual city');assert.equal(ui.button.disabled,false);
  }
});
test('provider error keeps detected coordinates and manually entered address', async()=>{
  const ui=setup({success:false,error:'Try manually'});ui.elements.address.value='Manual road';ui.click();await ui.success();
  assert.equal(ui.elements.address.value,'Manual road');assert.equal(ui.elements.longitude.value,'77.000000');assert.match(ui.status.textContent,/Enter the address manually/);
});
test('autofill does not overwrite edits made while lookup is pending',async()=>{
  const ui=setup();ui.click();ui.elements.city.value='Typed while waiting';await ui.success();assert.equal(ui.elements.city.value,'Typed while waiting');
});
