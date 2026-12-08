import React, { useRef, useEffect } from 'react';
import { useThree, useFrame } from '@react-three/fiber';
import * as THREE from 'three';

// Component to sync camera with viewcube
export const CameraSync: React.FC<{ controlsRef?: React.RefObject<any> }> = ({ controlsRef }) => {
  const { camera } = useThree();
  
  // Initial sync when camera is ready
  useEffect(() => {
    // Apply 180° Y rotation offset to align with ViewCube coordinate system
    const offset = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), Math.PI);
    const adjustedQuat = camera.quaternion.clone().multiply(offset);
    
    window.dispatchEvent(new CustomEvent('mainCameraChange', {
      detail: { quaternion: adjustedQuat }
    }));
  }, [camera]);
  
  useFrame(() => {
    // Apply 180° Y rotation offset to align with ViewCube coordinate system
    const offset = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), Math.PI);
    const adjustedQuat = camera.quaternion.clone().multiply(offset);
    
    window.dispatchEvent(new CustomEvent('mainCameraChange', {
      detail: { quaternion: adjustedQuat }
    }));
  });
  
  return null;
};

// Component to handle viewcube navigation events
export const ViewcubeNavigation: React.FC<{ controlsRef: React.RefObject<any> }> = ({ controlsRef }) => {
  const { camera, invalidate } = useThree();
  const targetPosition = useRef<THREE.Vector3 | null>(null);
  const isAnimating = useRef(false);
  const animationFrame = useRef<number | undefined>(undefined);
  
  useEffect(() => {
    const handleNavigate = (e: CustomEvent) => {
      const { position } = e.detail;

      // Orbit around the CURRENT controls target — i.e. the model centre.
      // For the full motor that's the origin; for a 1/4 sector the fit set it
      // to the sector midpoint (cx,cy). Hard-coding (0,0,0) here was what made
      // a face-click fling the off-centre sector into a corner.
      const center = controlsRef.current?.target
        ? controlsRef.current.target.clone()
        : new THREE.Vector3(0, 0, 0);

      // Use fixed distance for standard views; offset from the model centre.
      const distance = 250;
      const direction = position.clone().normalize();
      const newPosition = center.clone().add(direction.multiplyScalar(distance));

      // Animate camera to new position
      isAnimating.current = true;
      targetPosition.current = newPosition;

      const startPosition = camera.position.clone();
      const startTime = performance.now();
      const duration = 500; // 500ms animation

      const animate = (time: number) => {
        const elapsed = time - startTime;
        const progress = Math.min(elapsed / duration, 1);

        // Ease out cubic
        const eased = 1 - Math.pow(1 - progress, 3);

        camera.position.lerpVectors(startPosition, newPosition, eased);
        camera.lookAt(center);

        if (controlsRef.current) {
          controlsRef.current.target.copy(center);
          controlsRef.current.update();
        }
        // The camera moved outside r3f's knowledge — in demand-mode
        // rendering (see the <Canvas>) every step has to ask for a frame.
        invalidate();

        if (progress < 1) {
          animationFrame.current = requestAnimationFrame(animate);
        } else {
          isAnimating.current = false;
        }
      };
      
      if (animationFrame.current) {
        cancelAnimationFrame(animationFrame.current);
      }
      animationFrame.current = requestAnimationFrame(animate);
    };
    
    window.addEventListener('viewcubeNavigate', handleNavigate as EventListener);
    return () => {
      window.removeEventListener('viewcubeNavigate', handleNavigate as EventListener);
      if (animationFrame.current) {
        cancelAnimationFrame(animationFrame.current);
      }
    };
  }, [camera, controlsRef, invalidate]);
  
  return null;
};
