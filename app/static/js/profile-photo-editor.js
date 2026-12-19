/**
 * BeyondTour - Profile Photo Drag & Drop Uploader + Crop/Rotate Editor
 */
function profilePhotoEditor(initialUrl) {
  return {
    avatarUrl: initialUrl || '',
    isDraggingOver: false,
    editorOpen: false,
    isUploading: false,
    statusMsg: '',
    errorMsg: '',

    // Image & transform state
    img: null,
    rotation: 0,      // degrees: 0, 90, 180, 270
    flipX: 1,         // 1 or -1
    zoom: 1,          // 1.0 to 3.0
    offsetX: 0,       // pan X in canvas px
    offsetY: 0,       // pan Y in canvas px
    isPanning: false,
    panStartX: 0,
    panStartY: 0,
    canvasSize: 260,

    handleDrop(e) {
      this.isDraggingOver = false;
      const file = e.dataTransfer?.files?.[0];
      if (file) this.loadFile(file);
    },

    handleFileSelect(e) {
      const file = e.target?.files?.[0];
      if (file) this.loadFile(file);
      if (e.target) e.target.value = '';
    },

    loadFile(file) {
      this.errorMsg = '';
      this.statusMsg = '';
      const hasImageMime = file.type && file.type.startsWith('image/');
      const hasImageExt = /\.(jpe?g|png|webp|gif|bmp)$/i.test(file.name || '');
      if (!hasImageMime && !hasImageExt) {
        this.errorMsg = 'Please select a valid image file (JPG, PNG, or WEBP).';
        return;
      }
      const reader = new FileReader();
      reader.onerror = () => {
        this.errorMsg = 'Could not read the selected image file.';
      };
      reader.onload = (ev) => {
        const image = new Image();
        image.onerror = () => {
          this.errorMsg = 'Unsupported or corrupted image file. Please try JPG, PNG, or WEBP.';
        };
        image.onload = () => {
          this.img = image;
          this.resetTransform();
          this.editorOpen = true;
          this.$nextTick(() => this.drawCanvas());
        };
        image.src = ev.target.result;
      };
      reader.readAsDataURL(file);
    },

    resetTransform() {
      this.rotation = 0;
      this.flipX = 1;
      this.zoom = 1;
      this.offsetX = 0;
      this.offsetY = 0;
      this.drawCanvas();
    },

    rotateLeft() {
      this.rotation = (this.rotation - 90 + 360) % 360;
      this.drawCanvas();
    },

    rotateRight() {
      this.rotation = (this.rotation + 90) % 360;
      this.drawCanvas();
    },

    toggleFlip() {
      this.flipX = this.flipX * -1;
      this.drawCanvas();
    },

    startPan(e) {
      this.isPanning = true;
      const pt = e.touches ? e.touches[0] : e;
      this.panStartX = pt.clientX - this.offsetX;
      this.panStartY = pt.clientY - this.offsetY;
    },

    onPan(e) {
      if (!this.isPanning) return;
      const pt = e.touches ? e.touches[0] : e;
      this.offsetX = pt.clientX - this.panStartX;
      this.offsetY = pt.clientY - this.panStartY;
      this.drawCanvas();
    },

    endPan() {
      this.isPanning = false;
    },

    renderToCanvas(canvas, size, displaySize) {
      if (!this.img || !canvas) return;
      const ctx = canvas.getContext('2d');
      canvas.width = size;
      canvas.height = size;
      if (displaySize) {
        canvas.style.width = `${displaySize}px`;
        canvas.style.height = `${displaySize}px`;
      }
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.clearRect(0, 0, size, size);
      ctx.fillStyle = '#F7F3EC';
      ctx.fillRect(0, 0, size, size);

      const scaleFactor = size / this.canvasSize;
      const iw = this.img.naturalWidth || this.img.width;
      const ih = this.img.naturalHeight || this.img.height;
      const baseScale = Math.max(size / iw, size / ih);
      const drawScale = baseScale * this.zoom;

      ctx.save();
      ctx.translate(size / 2 + this.offsetX * scaleFactor, size / 2 + this.offsetY * scaleFactor);
      ctx.rotate((this.rotation * Math.PI) / 180);
      ctx.scale(this.flipX * drawScale, drawScale);
      ctx.drawImage(this.img, -iw / 2, -ih / 2);
      ctx.restore();
    },

    drawCanvas() {
      const canvas = this.$refs.cropCanvas;
      if (!canvas) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 3);
      this.renderToCanvas(canvas, Math.round(this.canvasSize * dpr), this.canvasSize);
    },

    async applyAndSave() {
      if (!this.img) return;
      this.isUploading = true;
      this.errorMsg = '';
      this.statusMsg = '';

      const outCanvas = document.createElement('canvas');
      this.renderToCanvas(outCanvas, 640);
      const dataUrl = outCanvas.toDataURL('image/jpeg', 0.92);

      const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';

      try {
        const res = await fetch('/auth/profile/upload-photo', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken
          },
          body: JSON.stringify({ image_data: dataUrl })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          this.errorMsg = data.error || 'Failed to upload photo.';
          this.isUploading = false;
          return;
        }
        this.avatarUrl = data.avatar_url;
        const avatarInput = document.getElementById('avatar_url_input');
        if (avatarInput) avatarInput.value = data.avatar_url;
        const leftAvatar = document.getElementById('profile-left-avatar');
        if (leftAvatar) {
          leftAvatar.innerHTML = `<img src="${data.avatar_url}" alt="Profile" referrerpolicy="no-referrer" class="w-full h-full rounded-full object-cover border-2 border-stone">`;
        }
        const navAvatarWrap = document.getElementById('navbar-avatar-wrap');
        if (navAvatarWrap) {
          const existingImg = navAvatarWrap.querySelector('img');
          if (existingImg) {
            existingImg.src = data.avatar_url;
            existingImg.style.display = '';
          } else {
            const firstDiv = navAvatarWrap.querySelector('div');
            if (firstDiv) {
              const img = document.createElement('img');
              img.src = data.avatar_url;
              img.alt = 'Profile';
              img.referrerPolicy = 'no-referrer';
              img.className = 'w-9 h-9 rounded-full object-cover border border-sage/50';
              navAvatarWrap.replaceChild(img, firstDiv);
            }
          }
        }
        this.editorOpen = false;
        this.statusMsg = 'Photo cropped & saved!';
      } catch (err) {
        this.errorMsg = 'Upload error. Please try again.';
      } finally {
        this.isUploading = false;
      }
    }
  };
}

window.profilePhotoEditor = profilePhotoEditor;
