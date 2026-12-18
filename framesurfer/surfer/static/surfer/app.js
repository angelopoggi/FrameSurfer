const reveal = document.querySelector('#reveal');
if (reveal) {
    const password = document.querySelector('#id_password');
    reveal.hidden = false;
    reveal.onclick = () => {
        const visible = password.type === 'password';
        password.type = visible ? 'text' : 'password';
        reveal.setAttribute('aria-label', visible ? 'Hide password' : 'Show password');
    };
}

// Draw a reproducible landscape locally, including its reflection and paper grain.
function landscape(canvas, index) {
    const c = canvas.getContext('2d');
    const palettes = [
        ['#679caa','#ffbb89','#ffe5af','#d79679','#aa8680','#697786','#395e70','#194351','#092932'],
        ['#404b7e','#df99a1','#ffd1a2','#b98293','#896989','#625880','#434468','#272c50','#131932'],
        ['#51797d','#cad8bd','#fff3c2','#9da995','#758f85','#527775','#386060','#1c4544','#092b31']
    ];
    const colors = palettes[index];
    let seed = 654 + index;
    const random = () => (seed = seed * 16807 % 2147483647) / 2147483647;
    const sky = c.createLinearGradient(0,0,0,1800);
    colors.slice(0,3).concat(colors[1],colors[0]).forEach((color,i) => sky.addColorStop(i/4,color));
    c.fillStyle = sky;
    c.fillRect(0,0,1200,1500);
    const sun = [730,470,640][index];
    c.fillStyle = '#fff6cf';
    c.beginPath();
    c.arc(sun,505,112,0,Math.PI*2);
    c.fill();

    function pine(x,y,h) {
        c.fillRect(x-h*.009,y-h,h*.018,h);
        for(let j=0;j<65;j++) {
            const t = random()*.86;
            const width = h*(.01+t*.17)*(.4+random()*.6);
            const top = y-h+t*h;
            c.beginPath();
            c.moveTo(x,top);
            c.lineTo(x+(random()>.5?width:-width),top+h*.09);
            c.lineTo(x,top+h*.075);
            c.fill();
        }
    }

    function ridge(layer, base, slope, amplitude) {
        c.fillStyle = colors[layer];
        const waves = Array.from({length:9},(_,i) => [random()*7, 190/2**i, amplitude*.54**i]);
        for(let x=0;x<1200;x++) {
            let y = base + slope*(x-600);
            for(const [phase,period,height] of waves) y += height*Math.sin(phase+x/period);
            c.fillRect(x,Math.round(y),1,Math.max(0,900-y));
            if(layer>=6 && random()<.38 && y<895) pine(x,y+4,random()**3*[12,37,115][layer-6]+6);
        }
    }
    ridge(3,640,.02,57);
    ridge(4,716,-.21,62);
    ridge(5,770,.32,58);
    ridge(6,840,-.28,40);
    ridge(7,933,.41,38);
    for(let y=900;y<1500;y++) {
        const depth = (y-900)/600;
        const offset = (random()-.5)*(9+depth*100);
        c.globalAlpha = .88-depth*.57;
        c.drawImage(canvas,0,1799-y,1200,1,offset-60,y,1320,1);
        c.globalAlpha = random()*.65;
        c.fillStyle = '#fff5bb';
        c.fillRect(sun+(random()-.5)*(65+depth*230),y,random()*60,1+depth*3);
    }
    c.globalAlpha = 1;
    c.fillStyle = colors[8];
    for(let x=0;x<1200;x++) {
        const y = 1390-270*Math.pow(Math.abs(x-455)/745,2)+15*Math.sin(x/66);
        c.fillRect(x,y,1,1500-y);
        if(random()<.2) pine(x,y+20,40+random()**3*(50+360*Math.pow(Math.abs(x-455)/745,2)));
    }
    c.strokeStyle = colors[8];
    for(const [x,y,w] of [[341,430,24],[402,399,16],[459,426,12],[302,468,14],[375,458,10]]) {
        c.lineWidth = w/6;
        c.beginPath();
        c.moveTo(x-w,y-w*.35);
        c.quadraticCurveTo(x-5,y-w*.35,x,y+4);
        c.quadraticCurveTo(x+4,y-w*.5,x+w,y-w*.62);
        c.stroke();
    }
    const pixels = c.getImageData(0,0,1200,1500);
    for(let i=0;i<pixels.data.length;i+=4) {
        const noise = (random()-.5)*23;
        for(let k=0;k<3;k++) pixels.data[i+k]+=noise;
    }
    c.putImageData(pixels,0,0);
}

const canvas = document.querySelector('canvas');
if (canvas) {
    let index = 0;
    landscape(canvas,index);
    const caption = document.querySelector('.caption');
    if (caption) {
        caption.hidden = false;
        caption.querySelectorAll('button').forEach(button => {
            button.onclick = () => {
                index = (index+Number(button.dataset.step)+3)%3;
                landscape(canvas,index);
                caption.querySelector('em').textContent = ['Still Waters','Violet Dusk','Morning Mist'][index];
            };
        });
    }
}
