var JFW = (function () {
    function quote(s) {var out=String.fromCharCode(34),bs=String.fromCharCode(92);s=String(s);for(var i=0;i<s.length;i++){var n=s.charCodeAt(i);if(n===34||n===92)out+=bs+s.charAt(i);else if(n<32)out+=bs+'u'+('0000'+n.toString(16)).slice(-4);else out+=s.charAt(i);}return out+String.fromCharCode(34);}
    function stringify(v) {
        if(v === null || v === undefined) return 'null';
        if(typeof v === 'string') return quote(v);
        if(typeof v === 'number') return isFinite(v)?String(v):'null';
        if(typeof v === 'boolean') return v?'true':'false';
        var a=[],i,k;
        if(v instanceof Array){for(i=0;i<v.length;i++)a.push(stringify(v[i]));return '['+a.join(',')+']';}
        for(k in v)if(v.hasOwnProperty(k))a.push(quote(k)+':'+stringify(v[k]));
        return '{'+a.join(',')+'}';
    }
    function read(file) {var f=new File(file);f.encoding='UTF-8';if(!f.open('r'))throw Error('Cannot read '+file);var t=f.read();f.close();if(t.charCodeAt(0)===65279)t=t.substr(1);return t;}
    function write(file,data){var f=new File(file);f.encoding='UTF-8';if(!f.open('w'))throw Error('Cannot write '+file);f.write(stringify(data));f.close();}
    function request(){return eval('('+read($.global.JFW_REQUEST)+')');}
    function bounds(v){return [Number(v[0]),Number(v[1]),Number(v[2]),Number(v[3])];}
    function isBlack(c) {
        return c && ((c.typename === 'GrayColor' && c.gray === 100) ||
            (c.typename === 'RGBColor' && c.red === 0 && c.green === 0 && c.blue === 0) ||
            (c.typename === 'CMYKColor' && c.cyan === 0 && c.magenta === 0 && c.yellow === 0 && c.black === 100));
    }

    function assertEditableTextBlack(doc) {
        for (var i = 0; i < doc.textFrames.length; i++) {
            var frame = doc.textFrames[i];
            if (!/\S/.test(frame.contents)) continue;
            var chars = frame.characters;
            for (var j = 0; j < chars.length; j++) {
                if (!/\S/.test(chars[j].contents)) continue;
                if (!isBlack(chars[j].characterAttributes.fillColor)) throw Error(
                    'EDITABLE_TEXT_COLOR: 文本框 #' + (i + 1) +
                    '「' + frame.contents.slice(0, 48) + '」第 ' + (j + 1) + ' 字不是纯黑。' +
                    '白底文字请设为 RGB #000000（CMYK 文档用 0/0/0/100）；' +
                    '非白底需要反白时，请走带背景核验的灰度例外流程。');
            }
        }
    }

    function normalizeImportedText(container, doc, source) {
        function isNearBlack(c) {
            return c && ((c.typename === 'GrayColor' && c.gray >= 75) ||
                (c.typename === 'RGBColor' && Math.max(c.red, c.green, c.blue) <= 64) ||
                (c.typename === 'CMYKColor' && c.black >= 75));
        }
        var changes = [];
        function collect(item) {
            if (item.typename === 'GroupItem') {
                for (var p = 0; p < item.pageItems.length; p++) collect(item.pageItems[p]);
            } else if (item.typename === 'TextFrame') {
                for (var j = 0; j < item.characters.length; j++) {
                    var character = item.characters[j];
                    if (!/\S/.test(character.contents)) continue;
                    var attributes = character.characterAttributes, color = attributes.fillColor;
                    if (isBlack(color)) continue;
                    if (!isNearBlack(color)) throw Error(
                        'EDITABLE_TEXT_COLOR_IMPORT: ' + source + '「' + item.contents.slice(0, 48) +
                        '」第 ' + (j + 1) + ' 字的填色需在导入时确认。' +
                        '白底请改为 #000000（CMYK 用 0/0/0/100）；非白底确需反白请走原图反白登记。');
                    changes.push(attributes);
                }
            }
        }
        if (container.typename === 'GroupItem') collect(container);
        else for (var i = 0; i < container.textFrames.length; i++) collect(container.textFrames[i]);
        if (!changes.length) return;
        var black;
        if (doc.documentColorSpace === DocumentColorSpace.CMYK) {
            black = new CMYKColor();
            black.cyan = black.magenta = black.yellow = 0;
            black.black = 100;
        } else {
            black = new RGBColor();
            black.red = black.green = black.blue = 0;
        }
        for (var k = 0; k < changes.length; k++) changes[k].fillColor = black;
    }
    return {normalizeImportedText:normalizeImportedText,assertEditableTextBlack:assertEditableTextBlack,stringify:stringify,read:read,write:write,request:request,bounds:bounds};
})();
