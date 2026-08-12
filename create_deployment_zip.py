import os
import zipfile

def create_zip():
    # Save the zip file in the parent folder
    zip_name = "../attendance_erp_deploy.zip"
    exclude_dirs = {'.venv', 'venv', '__pycache__', '.git', 'models', 'instance'}
    exclude_files = {'erp.db', 'create_deployment_zip.py'}
    
    with zipfile.ZipFile(zip_name, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk('.'):
            # Exclude folders
            dirs[:] = [d for d in dirs if d not in exclude_dirs]
            
            for file in files:
                if file in exclude_files or file.endswith('.zip') or file.endswith('.pyc'):
                    continue
                    
                file_path = os.path.join(root, file)
                
                # Normalize path separators for checking
                norm_path = file_path.replace('\\', '/')
                
                # Exclude dataset images, visitor alert images, and spoof images
                if 'static/dataset' in norm_path or 'static/unknown_faces' in norm_path or 'static/spoof_attempts' in norm_path:
                    continue
                    
                zip_record_name = os.path.relpath(file_path, '.')
                zipf.write(file_path, zip_record_name)
                print(f"Added to ZIP: {zip_record_name}")
                
    print(f"\n[SUCCESS] Created deployment package at: {os.path.abspath(zip_name)}")
    print("This ZIP is very lightweight and can be uploaded to PythonAnywhere without any size limit error!")

if __name__ == '__main__':
    create_zip()
