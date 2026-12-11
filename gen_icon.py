from PIL import Image

img = Image.open("smurf.jpg")
img.save("smurf.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32)])
